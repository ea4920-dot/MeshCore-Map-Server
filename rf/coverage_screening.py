"""Screen one proposed radio path using existing terrain and RF calculations.

The result is a conditional model-screening state, not evidence that a
repeater is active or that packets will be delivered.
"""

import math
import os
from collections.abc import Mapping

from rf.crc_engine_config import CRC_MODEL_ASSUMPTIONS
from wardriving.coverage_analysis import geographical_distance_m
from rf.rf_link_budget import (
    MODEL_ASSUMPTIONS as RF_MODEL_ASSUMPTIONS,
    RadioPathParameters,
    calculate_link_margin_db,
    free_space_path_loss_db,
    received_signal_power_dbm,
)

_RADIO_FIELDS = frozenset(
    (
        "transmit_power_dbm",
        "transmit_antenna_gain_dbi",
        "receive_antenna_gain_dbi",
        "transmit_system_loss_db",
        "receive_system_loss_db",
        "receiver_sensitivity_dbm",
    )
)
_VALID_DIRECTIONS = (
    "transmitter_to_receiver",
    "receiver_to_transmitter",
    "bidirectional",
)
_VALID_FRESNEL_STATUSES = frozenset(
    (
        "geometric_los_blocked",
        "insufficient_fresnel_clearance",
        "sufficient_fresnel_clearance",
        "terrain_unavailable",
        "unassessed",
    )
)
_SCREENING_ASSUMPTIONS = (
    "Terrain LOS uses the existing bounded DEM sampler and k=1 Earth-curvature model.",
    "The existing terrain path interpolates linearly in latitude and longitude.",
    "Fresnel clearance is a geometric first-zone screening criterion.",
    "RF diagnostics use explicit endpoint profiles and free-space path loss only.",
    "Diffraction, clutter, fading, interference, polarization, and antenna orientation are not modelled.",
    "A pass does not establish repeater activity, network backhaul, or successful communication.",
)


MAX_COVERAGE_TERRAIN_WORK_UNITS = 800_000


MAX_NATIVE_SITE_WORK_UNITS = 2_000_000

def create_terrain_work_budget(maximum=None, *, native_site=False):
    """Create a reusable instance of the planner's existing bounded budget."""
    from planning.repeater_planner import MAX_TERRAIN_WORK_UNITS, _TerrainWorkBudget

    if maximum is None:
        maximum = MAX_TERRAIN_WORK_UNITS
    cap = MAX_NATIVE_SITE_WORK_UNITS if native_site else MAX_COVERAGE_TERRAIN_WORK_UNITS
    if (
        isinstance(maximum, bool)
        or not isinstance(maximum, int)
        or not 0 <= maximum <= cap
    ):
        raise ValueError(
            f"maximum must be an integer in [0, {cap}]"
        )
    return _TerrainWorkBudget(maximum=maximum)


def _finite_number(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _coordinates(value, name):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError(f"{name} must be a (latitude, longitude) pair")
    latitude = _finite_number(f"{name} latitude", value[0])
    longitude = _finite_number(f"{name} longitude", value[1])
    if not -90 <= latitude <= 90:
        raise ValueError(f"{name} latitude must be in [-90, 90]")
    if not -180 <= longitude <= 180:
        raise ValueError(f"{name} longitude must be in [-180, 180]")
    return latitude, longitude


def _profile_values(profile, name):
    if profile is None:
        return None
    if isinstance(profile, RadioPathParameters):
        return {field: getattr(profile, field) for field in _RADIO_FIELDS}
    if not isinstance(profile, Mapping):
        raise TypeError(f"{name} must be a radio-parameter mapping or None")
    unknown_fields = set(profile) - _RADIO_FIELDS
    if unknown_fields:
        raise ValueError(f"{name} contains unsupported radio fields")
    return profile


def _direction_parameters(
    source_profile,
    destination_profile,
    source_name,
    destination_name,
):
    if source_profile is None:
        return None, [f"{source_name}_radio_profile_missing"]
    if destination_profile is None:
        return None, [f"{destination_name}_radio_profile_missing"]

    required = (
        (source_profile, source_name, (
            "transmit_power_dbm",
            "transmit_antenna_gain_dbi",
            "transmit_system_loss_db",
        )),
        (destination_profile, destination_name, (
            "receive_antenna_gain_dbi",
            "receive_system_loss_db",
            "receiver_sensitivity_dbm",
        )),
    )
    missing = []
    for profile, endpoint_name, fields in required:
        if profile is None:
            missing.append(f"{endpoint_name}_radio_profile_missing")
            continue
        if any(profile.get(field) is None for field in fields):
            missing.append(f"{endpoint_name}_radio_profile_incomplete")
    if missing:
        return None, missing

    parameters = RadioPathParameters(
        transmit_power_dbm=source_profile["transmit_power_dbm"],
        transmit_antenna_gain_dbi=source_profile["transmit_antenna_gain_dbi"],
        receive_antenna_gain_dbi=destination_profile["receive_antenna_gain_dbi"],
        transmit_system_loss_db=source_profile["transmit_system_loss_db"],
        receive_system_loss_db=destination_profile["receive_system_loss_db"],
        receiver_sensitivity_dbm=destination_profile["receiver_sensitivity_dbm"],
    )
    return parameters, []


def _validate_budget(budget):
    if budget is None:
        return create_terrain_work_budget()
    required_methods = (
        "check_deadline",
        "charge",
        "mark_unassessed",
        "mark_unavailable",
    )
    if any(not callable(getattr(budget, name, None)) for name in required_methods):
        raise TypeError("budget must be a compatible shared terrain-work budget")
    if not all(
        hasattr(budget, name)
        for name in ("remaining", "last_failure_status", "last_failure_reason")
    ):
        raise TypeError("budget must expose the existing terrain-work budget state")
    return budget


def _terrain_result(
    first,
    second,
    first_height_m,
    second_height_m,
    radio_frequency_mhz,
    fresnel_clearance_fraction,
    datasets,
    terrain_evaluator,
    budget,
    deadline,
):
    if not budget.check_deadline(deadline):
        return {
            "geometric_los": None,
            "fresnel_status": "unassessed",
            "minimum_fresnel_clearance_m": None,
            "minimum_fresnel_clearance_ratio": None,
            "terrain_failure_reason": budget.last_failure_reason,
        }

    if terrain_evaluator is not None:
        result = terrain_evaluator(
            first=first,
            second=second,
            first_height_m=first_height_m,
            second_height_m=second_height_m,
            radio_frequency_mhz=radio_frequency_mhz,
            fresnel_clearance_fraction=fresnel_clearance_fraction,
            budget=budget,
            deadline=deadline,
        )
    else:
        from planning.repeater_planner import _los, _los_analysis

        terrain_datasets = datasets if datasets is not None else ()
        if (
            radio_frequency_mhz is not None
            and fresnel_clearance_fraction is not None
        ):
            result = _los_analysis(
                terrain_datasets,
                first,
                second,
                first_height_m,
                second_height_m,
                radio_frequency_mhz=radio_frequency_mhz,
                fresnel_clearance_fraction=fresnel_clearance_fraction,
                budget=budget,
                deadline=deadline,
            )
        else:
            geometric_los = _los(
                terrain_datasets,
                first,
                second,
                first_height_m,
                second_height_m,
                budget=budget,
                deadline=deadline,
            )
            result = {
                "geometric_los": geometric_los,
                "fresnel_status": (
                    "geometric_los_blocked"
                    if geometric_los is False
                    else "unassessed"
                    if geometric_los is True
                    else (
                        "unassessed"
                        if budget.last_failure_status == "unassessed"
                        else "terrain_unavailable"
                    )
                ),
                "minimum_fresnel_clearance_m": None,
                "minimum_fresnel_clearance_ratio": None,
                "terrain_failure_reason": budget.last_failure_reason,
            }

    if not isinstance(result, Mapping):
        raise TypeError("terrain evaluator must return a terrain-analysis mapping")
    required_fields = ("geometric_los", "fresnel_status")
    if any(field not in result for field in required_fields):
        raise ValueError("terrain evaluator result is missing required LOS fields")
    geometric_los = result["geometric_los"]
    fresnel_status = result["fresnel_status"]
    if (
        geometric_los is not True
        and geometric_los is not False
        and geometric_los is not None
    ):
        raise ValueError("terrain evaluator geometric_los must be bool or None")
    if (
        not isinstance(fresnel_status, str)
        or fresnel_status not in _VALID_FRESNEL_STATUSES
    ):
        raise ValueError("terrain evaluator returned an unsupported Fresnel status")
    if (geometric_los is False) != (fresnel_status == "geometric_los_blocked"):
        raise ValueError("terrain evaluator returned inconsistent LOS/Fresnel statuses")

    minimum_clearance = result.get("minimum_fresnel_clearance_m")
    minimum_ratio = result.get("minimum_fresnel_clearance_ratio")
    if minimum_clearance is not None:
        minimum_clearance = _finite_number(
            "minimum_fresnel_clearance_m", minimum_clearance
        )
    if minimum_ratio is not None:
        minimum_ratio = _finite_number(
            "minimum_fresnel_clearance_ratio", minimum_ratio
        )
    failure_reason = result.get("terrain_failure_reason")
    if failure_reason is not None and not isinstance(failure_reason, str):
        raise ValueError("terrain_failure_reason must be a string or None")

    if (
        geometric_los is not False
        and (radio_frequency_mhz is None or fresnel_clearance_fraction is None)
    ):
        fresnel_status = "unassessed"
        minimum_clearance = None
        minimum_ratio = None

    if not budget.check_deadline(deadline):
        return {
            "geometric_los": None,
            "fresnel_status": "unassessed",
            "minimum_fresnel_clearance_m": None,
            "minimum_fresnel_clearance_ratio": None,
            "terrain_failure_reason": budget.last_failure_reason,
        }
    return {
        "geometric_los": geometric_los,
        "fresnel_status": fresnel_status,
        "minimum_fresnel_clearance_m": minimum_clearance,
        "minimum_fresnel_clearance_ratio": minimum_ratio,
        "terrain_failure_reason": failure_reason,
        "diffraction_loss_db": result.get("diffraction_loss_db"),
        "basic_transmission_loss_db": result.get("basic_transmission_loss_db"),
    }


def screen_radio_path(
    transmitter_coordinates,
    receiver_coordinates,
    transmitter_antenna_height_m,
    receiver_antenna_height_m,
    radio_frequency_mhz=None,
    transmitter_radio_profile=None,
    receiver_radio_profile=None,
    required_link_margin_db=None,
    fresnel_clearance_fraction=None,
    *,
    direction="bidirectional",
    network_assumptions_available=None,
    datasets=None,
    terrain_evaluator=None,
    budget=None,
    deadline=None,
):
    """Screen a link with ``(latitude, longitude)`` endpoint coordinates.

    Radio profiles use the fields in :class:`rf_link_budget.RadioPathParameters`.
    A directional transmission uses the source endpoint's transmit settings and
    the destination endpoint's receive settings. Bidirectional screening uses
    a separate such calculation in each direction.

    ``terrain_evaluator``, when supplied, is called once with endpoint tuples,
    endpoint heights, optional frequency/Fresnel values, and the shared
    ``budget``/monotonic ``deadline``. It must return the mapping produced by
    ``repeater_planner._los_analysis``. Otherwise, the existing bounded planner
    terrain sampler is used with ``datasets``.

    ``network_assumptions_available`` must be explicitly true for a screening
    pass; this caller assertion does not prove that either endpoint is online.
    """
    first = _coordinates(transmitter_coordinates, "transmitter_coordinates")
    second = _coordinates(receiver_coordinates, "receiver_coordinates")
    first_height = _finite_number(
        "transmitter_antenna_height_m", transmitter_antenna_height_m
    )
    second_height = _finite_number(
        "receiver_antenna_height_m", receiver_antenna_height_m
    )
    if first_height < 0 or second_height < 0:
        raise ValueError("antenna heights must not be negative")
    if direction not in _VALID_DIRECTIONS:
        raise ValueError(f"direction must be one of {_VALID_DIRECTIONS}")
    if (
        network_assumptions_available is not True
        and network_assumptions_available is not False
        and network_assumptions_available is not None
    ):
        raise ValueError("network_assumptions_available must be bool or None")
    if deadline is not None:
        deadline = _finite_number("deadline", deadline)
    if terrain_evaluator is not None and not callable(terrain_evaluator):
        raise TypeError("terrain_evaluator must be callable")
    if terrain_evaluator is not None and datasets is not None:
        raise ValueError("supply datasets or terrain_evaluator, not both")
    if datasets is not None and not isinstance(datasets, (list, tuple)):
        raise TypeError("datasets must be a list or tuple of raster datasets")

    frequency = None
    frequency_hz = None
    if radio_frequency_mhz is not None:
        frequency = _finite_number("radio_frequency_mhz", radio_frequency_mhz)
        if frequency <= 0:
            raise ValueError("radio_frequency_mhz must be greater than zero")
        frequency_hz = frequency * 1_000_000
        if not math.isfinite(frequency_hz):
            raise ValueError("radio_frequency_mhz is outside the supported range")

    margin_threshold = None
    if required_link_margin_db is not None:
        margin_threshold = _finite_number(
            "required_link_margin_db", required_link_margin_db
        )

    # Explicit reliability reserve, not an empirical clutter correction.
    if os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" and margin_threshold is not None:
        reserve = float(os.environ.get("RF_CRC_MIN_MARGIN_DB", "10"))
        if not math.isfinite(reserve) or not 0 <= reserve <= 40:
            raise ValueError("RF_CRC_MIN_MARGIN_DB must be between 0 and 40")
        margin_threshold = max(margin_threshold, reserve)

    fresnel_fraction = None
    if fresnel_clearance_fraction is not None:
        fresnel_fraction = _finite_number(
            "fresnel_clearance_fraction", fresnel_clearance_fraction
        )
        if not 0 <= fresnel_fraction <= 1:
            raise ValueError("fresnel_clearance_fraction must be in [0, 1]")

    transmitter_profile = _profile_values(
        transmitter_radio_profile, "transmitter_radio_profile"
    )
    receiver_profile = _profile_values(
        receiver_radio_profile, "receiver_radio_profile"
    )
    active_budget = _validate_budget(budget)

    distance_m = geographical_distance_m(*first, *second)
    if distance_m is None:
        raise ValueError("endpoint coordinates are invalid")
    if distance_m == 0:
        failure_reasons = []
        unknown_reasons = ["zero_distance_link"]
        if network_assumptions_available is not True:
            unknown_reasons.append(
                "network_assumptions_unavailable"
                if network_assumptions_available is False
                else "network_assumptions_not_supplied"
            )
        if radio_frequency_mhz is None:
            unknown_reasons.append("radio_frequency_missing")
        if margin_threshold is None:
            unknown_reasons.append("required_link_margin_threshold_missing")
        if fresnel_fraction is None:
            unknown_reasons.append("fresnel_clearance_fraction_missing")
        return _result(
            state="unknown",
            direction=direction,
            distance_m=distance_m,
            frequency=frequency,
            margin_threshold=margin_threshold,
            fresnel_fraction=fresnel_fraction,
            terrain={
                "geometric_los": None,
                "fresnel_status": "unassessed",
                "minimum_fresnel_clearance_m": None,
                "minimum_fresnel_clearance_ratio": None,
                "terrain_failure_reason": "zero_distance_link",
            },
            path_loss=None,
            directional_results={},
            minimum_link_margin=None,
            failure_reasons=failure_reasons,
            unknown_reasons=unknown_reasons,
            unassessed_reasons=[],
            network_assumptions_available=network_assumptions_available,
            budget=active_budget,
        )

    failure_reasons = []
    unknown_reasons = []
    unassessed_reasons = []
    if frequency is None:
        unknown_reasons.append("radio_frequency_missing")
    if margin_threshold is None:
        unknown_reasons.append("required_link_margin_threshold_missing")
    if fresnel_fraction is None:
        unknown_reasons.append("fresnel_clearance_fraction_missing")
    if network_assumptions_available is not True:
        unknown_reasons.append(
            "network_assumptions_unavailable"
            if network_assumptions_available is False
            else "network_assumptions_not_supplied"
        )

    directions = (
        _VALID_DIRECTIONS[:2]
        if direction == "bidirectional"
        else (direction,)
    )
    directional_profiles = {
        "transmitter_to_receiver": (transmitter_profile, receiver_profile),
        "receiver_to_transmitter": (receiver_profile, transmitter_profile),
    }
    directional_results = {}
    path_loss = _path_loss_if_available(frequency_hz, distance_m)
    for direction_name in directions:
        source_profile, destination_profile = directional_profiles[direction_name]
        source_name, destination_name = (
            ("transmitter", "receiver")
            if direction_name == "transmitter_to_receiver"
            else ("receiver", "transmitter")
        )
        parameters, missing_reasons = _direction_parameters(
            source_profile,
            destination_profile,
            source_name,
            destination_name,
        )
        unknown_reasons.extend(missing_reasons)
        predicted_power = None
        margin = None
        margin_satisfied = None
        sensitivity = None
        if parameters is not None and path_loss is not None:
            predicted_power = received_signal_power_dbm(parameters, path_loss)
            sensitivity = parameters.receiver_sensitivity_dbm
            margin = calculate_link_margin_db(predicted_power, sensitivity)
            if margin_threshold is not None:
                margin_satisfied = margin >= margin_threshold
                if not margin_satisfied:
                    failure_reasons.append(
                        f"{direction_name}_link_margin_below_threshold"
                    )
        directional_results[direction_name] = {
            "free_space_path_loss_db": path_loss,
            "predicted_received_power_dbm": predicted_power,
            "receiver_sensitivity_dbm": sensitivity,
            "link_margin_db": margin,
            "required_link_margin_db": margin_threshold,
            "margin_satisfied": margin_satisfied,
        }

    if abs(second[1] - first[1]) >= 180:
        active_budget.mark_unassessed("antimeridian_path_unsupported")
        terrain = {
            "geometric_los": None,
            "fresnel_status": "unassessed",
            "minimum_fresnel_clearance_m": None,
            "minimum_fresnel_clearance_ratio": None,
            "terrain_failure_reason": "antimeridian_path_unsupported",
        }
    else:
        terrain = None
        if terrain_evaluator is None and fresnel_fraction is not None:
            from rf.crc_engine_config import site_cached_coverage_loss
            cached_loss = site_cached_coverage_loss(
                first, second, first_height, second_height, frequency,
                active_budget, deadline)
            if cached_loss is not None:
                terrain = dict(geometric_los=None, fresnel_status="unassessed",
                               minimum_fresnel_clearance_m=None,
                               minimum_fresnel_clearance_ratio=None,
                               terrain_failure_reason=None,
                               basic_transmission_loss_db=cached_loss,
                               area_loss_only=True)
        if terrain is None:
            terrain = _terrain_result(
                first,
                second,
                first_height,
                second_height,
                frequency,
                fresnel_fraction,
                datasets,
                terrain_evaluator,
                active_budget,
                deadline,
            )
    crc_mode = os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812"
    diffraction_mode = os.environ.get("RF_PROPAGATION_MODEL") == "bullington"
    loss = terrain.get("diffraction_loss_db")
    if crc_mode:
        basic = terrain.get("basic_transmission_loss_db")
        if basic is None or path_loss is None:
            failure_reasons = [r for r in failure_reasons if not r.endswith("_link_margin_below_threshold")]
            for result in directional_results.values():
                result.update(predicted_received_power_dbm=None, link_margin_db=None, margin_satisfied=None)
            unassessed_reasons.append("crc_profile_unavailable")
        else:
            failure_reasons = [r for r in failure_reasons if not r.endswith("_link_margin_below_threshold")]
            for name, result in directional_results.items():
                if result["link_margin_db"] is not None:
                    adjustment = basic - path_loss
                    result["predicted_received_power_dbm"] -= adjustment
                    result["link_margin_db"] -= adjustment
                    result["basic_transmission_loss_db"] = basic
                    if margin_threshold is not None:
                        result["margin_satisfied"] = result["link_margin_db"] >= margin_threshold
                        if not result["margin_satisfied"]:
                            failure_reasons.append(f"{name}_link_margin_below_threshold")
    elif diffraction_mode and loss is not None:
        loss = _finite_number("diffraction_loss_db", loss)
        if loss < 0:
            raise ValueError("negative diffraction loss")
        for name, result in directional_results.items():
            if result["link_margin_db"] is not None:
                result["predicted_received_power_dbm"] -= loss
                result["link_margin_db"] -= loss
                result["diffraction_loss_db"] = loss
                if margin_threshold is not None:
                    result["margin_satisfied"] = result["link_margin_db"] >= margin_threshold
                    if not result["margin_satisfied"]:
                        failure_reasons.append(f"{name}_link_margin_below_threshold")
    elif diffraction_mode:
        unassessed_reasons.append("diffraction_profile_unavailable")
    else:
        if terrain["geometric_los"] is False:
            failure_reasons.append("geometric_los_blocked")
        if (
            fresnel_fraction is not None
            and frequency is not None
            and terrain["fresnel_status"] == "insufficient_fresnel_clearance"
        ):
            failure_reasons.append("insufficient_fresnel_clearance")
    if terrain["terrain_failure_reason"] is not None:
        unassessed_reasons.append(terrain["terrain_failure_reason"])
    elif crc_mode and terrain.get("area_loss_only") is True:
        pass  # Valid native propagation; geometry intentionally not requested.
    elif terrain["geometric_los"] is None:
        unassessed_reasons.append("terrain_assessment_unavailable")
    elif (
        fresnel_fraction is not None
        and frequency is not None
        and terrain["fresnel_status"] in ("terrain_unavailable", "unassessed")
        and terrain["geometric_los"] is not False
    ):
        unassessed_reasons.append("fresnel_assessment_unavailable")

    minimum_link_margin = None
    if direction == "bidirectional":
        margins = [
            result["link_margin_db"] for result in directional_results.values()
        ]
        if all(margin is not None for margin in margins):
            minimum_link_margin = min(margins)
    state = (
        "fail"
        if failure_reasons
        else "unassessed"
        if unassessed_reasons
        else "unknown"
        if unknown_reasons
        else "pass"
    )
    return _result(
        state=state,
        direction=direction,
        distance_m=distance_m,
        frequency=frequency,
        margin_threshold=margin_threshold,
        fresnel_fraction=fresnel_fraction,
        terrain=terrain,
        path_loss=path_loss,
        directional_results=directional_results,
        minimum_link_margin=minimum_link_margin,
        failure_reasons=failure_reasons,
        unknown_reasons=unknown_reasons,
        unassessed_reasons=unassessed_reasons,
        network_assumptions_available=network_assumptions_available,
        budget=active_budget,
    )


def _path_loss_if_available(frequency_hz, distance_m):
    return (
        free_space_path_loss_db(distance_m, frequency_hz)
        if frequency_hz is not None
        else None
    )


def _result(
    *,
    state,
    direction,
    distance_m,
    frequency,
    margin_threshold,
    fresnel_fraction,
    terrain,
    path_loss,
    directional_results,
    minimum_link_margin,
    failure_reasons,
    unknown_reasons,
    unassessed_reasons,
    network_assumptions_available,
    budget,
):
    single_direction = (
        next(iter(directional_results.values()))
        if len(directional_results) == 1
        else None
    )
    return {
        "state": state,
        "direction": direction,
        "distance_m": distance_m,
        "radio_frequency_mhz": frequency,
        "required_link_margin_db": margin_threshold,
        "fresnel_clearance_fraction": fresnel_fraction,
        "network_assumptions_available": network_assumptions_available,
        "geometric_los": terrain["geometric_los"],
        "fresnel_clearance_status": terrain["fresnel_status"],
        "minimum_fresnel_clearance_m": terrain[
            "minimum_fresnel_clearance_m"
        ],
        "minimum_fresnel_clearance_ratio": terrain[
            "minimum_fresnel_clearance_ratio"
        ],
        "free_space_path_loss_db": path_loss,
        "predicted_received_power_dbm": (
            single_direction["predicted_received_power_dbm"]
            if single_direction is not None
            else None
        ),
        "link_margin_db": (
            single_direction["link_margin_db"]
            if single_direction is not None
            else None
        ),
        "minimum_link_margin_db": minimum_link_margin,
        "directional_results": directional_results,
        "failure_reasons": list(dict.fromkeys(failure_reasons)),
        "unknown_reasons": list(dict.fromkeys(unknown_reasons)),
        "unassessed_reasons": list(dict.fromkeys(unassessed_reasons)),
        "terrain_failure_reason": terrain["terrain_failure_reason"],
        "terrain_work_remaining": budget.remaining,
        "communication_outcome_confirmed": False,
        "assumptions": (CRC_MODEL_ASSUMPTIONS if os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" else (*RF_MODEL_ASSUMPTIONS, *_SCREENING_ASSUMPTIONS) if os.environ.get("RF_PROPAGATION_MODEL") != "bullington" else (
            "Basic ITU-R P.526 Bullington diffraction; k=1; not delta-Bullington.",
            "Fresnel clearance is diagnostic; diffraction-adjusted margin determines viability.",
            "Clutter, fading and interference are not modelled; field verification required.")),
        **({"basic_transmission_loss_db": terrain.get("basic_transmission_loss_db"), "propagation_model": "crc_p1812"} if os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" else {}),
        **({"diffraction_loss_db": terrain.get("diffraction_loss_db"), "propagation_model": "bullington"}
           if os.environ.get("RF_PROPAGATION_MODEL") == "bullington" else {}),
    }
