"""Combine deterministic grid, path screening, and area aggregation.

Results are conditional model-screening estimates. They are not confirmed
coverage, repeater activity, backhaul, or packet-delivery outcomes.
"""

import math
import os
import time
from collections import Counter
from collections.abc import Iterable, Mapping, MutableMapping

from rf.coverage_gain import aggregate_coverage_gain
from rf.coverage_grid import generate_assessment_grid as generate_coverage_grid
from rf.coverage_screening import create_terrain_work_budget, screen_radio_path
from rf.rf_link_budget import RadioPathParameters

MAX_ASSESSMENT_CELLS = 1_000
MAX_EXISTING_REPEATERS = 4_000
MAX_PATH_EVALUATIONS = 10_000
_STATES = ("pass", "fail", "unknown", "unassessed")
_DIRECTIONS = (
    "transmitter_to_receiver",
    "receiver_to_transmitter",
    "bidirectional",
)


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


def _repeater_id(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{name} must be a non-empty string of at most 256 characters")
    return value


def _repeater_record(record, name, require_id):
    if not isinstance(record, Mapping):
        raise TypeError(f"{name} must be a mapping")
    repeater_id = (
        _repeater_id(record.get("repeater_id"), f"{name}.repeater_id")
        if require_id
        else None
    )
    if "coordinates" not in record or "antenna_height_m" not in record:
        raise ValueError(
            f"{name} must contain coordinates and antenna_height_m"
        )
    coordinates = _coordinates(record["coordinates"], f"{name}.coordinates")
    antenna_height_m = _finite_number(
        f"{name}.antenna_height_m", record["antenna_height_m"]
    )
    if antenna_height_m < 0:
        raise ValueError(f"{name}.antenna_height_m must not be negative")
    profile = record.get("radio_profile")
    if profile is not None and not isinstance(
        profile, (Mapping, RadioPathParameters)
    ):
        raise TypeError(
            f"{name}.radio_profile must be a mapping, RadioPathParameters, or None"
        )
    return {
        "repeater_id": repeater_id,
        "coordinates": coordinates,
        "antenna_height_m": antenna_height_m,
        "radio_profile": profile,
    }


def _bounded_records(values, name):
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise TypeError(f"{name} must be an iterable of repeater mappings")
    records = {}
    for index, value in enumerate(values):
        if index >= MAX_EXISTING_REPEATERS:
            raise ValueError(
                f"{name} exceeds the {MAX_EXISTING_REPEATERS}-repeater limit"
            )
        record = _repeater_record(value, f"{name}[{index}]", require_id=True)
        repeater_id = record["repeater_id"]
        if repeater_id in records:
            raise ValueError(f"duplicate repeater_id: {repeater_id}")
        records[repeater_id] = record
    return records


def _active_ids(values):
    if values is None:
        return None
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise TypeError("active_repeater_ids must be an iterable of repeater IDs or None")
    selected = []
    seen = set()
    for index, value in enumerate(values):
        if index >= MAX_EXISTING_REPEATERS:
            raise ValueError(
                f"active_repeater_ids exceeds the {MAX_EXISTING_REPEATERS}-repeater limit"
            )
        repeater_id = _repeater_id(value, f"active_repeater_ids[{index}]")
        if repeater_id in seen:
            raise ValueError(f"duplicate active repeater ID: {repeater_id}")
        seen.add(repeater_id)
        selected.append(repeater_id)
    return tuple(sorted(selected))


def _valid_limit(value, name, maximum):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in [1, {maximum}]")
    return value


def _classify_paths(states):
    if "pass" in states:
        return "pass"
    if "unassessed" in states:
        return "unassessed"
    if "unknown" in states:
        return "unknown"
    return "fail"


def _cache_value(value):
    if isinstance(value, Mapping):
        return tuple(sorted(
            (str(key), _cache_value(item))
            for key, item in value.items()
        ))
    if isinstance(value, (list, tuple)):
        return tuple(_cache_value(item) for item in value)
    if isinstance(value, RadioPathParameters):
        return tuple(
            (field, _cache_value(getattr(value, field)))
            for field in sorted(value.__dataclass_fields__)
        )
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return repr(value)


def _connected_state(local_state, backhaul_state):
    if local_state == "fail" or backhaul_state == "fail":
        return "fail"
    if local_state == "unassessed" or backhaul_state == "unassessed":
        return "unassessed"
    if local_state == "unknown" or backhaul_state == "unknown":
        return "unknown"
    return "pass"


def _mapping_for_gain(cells, proposed_state_key):
    return [
        {
            "cell_id": cell["cell_id"],
            "area_m2": cell["area_m2"],
            "existing_state": cell["existing_state"],
            "proposed_state": cell[proposed_state_key],
        }
        for cell in cells
    ]


def _spatially_balanced_cell_order(cells):
    """Visit all map quadrants early, retaining stable result ordering.

    Reverse the significant bits of a Morton (interleaved row/column) key.
    This is a deterministic multiscale traversal, not a change to the grid,
    cell areas, sample locations, or screening resolution.
    """
    if len(cells) < 2:
        return list(range(len(cells)))
    min_row = min(cell["grid_row"] for cell in cells)
    min_col = min(cell["grid_column"] for cell in cells)
    max_coordinate = max(
        max(cell["grid_row"] - min_row, cell["grid_column"] - min_col)
        for cell in cells
    )
    bits = max(1, max_coordinate.bit_length())

    def priority(index):
        cell = cells[index]
        row = cell["grid_row"] - min_row
        col = cell["grid_column"] - min_col
        morton = 0
        for bit in range(bits):
            morton |= ((col >> bit) & 1) << (2 * bit)
            morton |= ((row >> bit) & 1) << (2 * bit + 1)
        reversed_key = 0
        for bit in range(2 * bits):
            reversed_key = (reversed_key << 1) | ((morton >> bit) & 1)
        return reversed_key, index

    return sorted(range(len(cells)), key=priority)


def assess_geographical_coverage(
    boundary,
    cell_size_m,
    *,
    existing_repeaters=(),
    active_repeater_ids=None,
    proposed_repeater,
    receiver_radio_profile=None,
    receiver_antenna_height_m,
    radio_frequency_mhz,
    fresnel_clearance_fraction,
    required_link_margin_db,
    direction="bidirectional",
    dem_resolution_m=None,
    datasets=None,
    terrain_evaluator=None,
    budget=None,
    deadline=None,
    max_cells=MAX_ASSESSMENT_CELLS,
    max_path_evaluations=MAX_PATH_EVALUATIONS,
    existing_state_cache=None,
    manual_backhaul=None,
    manual_origin=None,
):
    """Assess local and conditionally network-connected coverage.

    ``existing_repeaters`` contains records with ``repeater_id``,
    ``coordinates`` as ``(latitude, longitude)``, ``antenna_height_m``, and an
    optional ``radio_profile`` mapping or ``RadioPathParameters``.
    ``proposed_repeater`` has the same location/height/profile fields, without
    a required ID. Profiles contain the endpoint fields accepted by
    :func:`screen_radio_path`.

    ``active_repeater_ids=None`` means the active-network scenario is unknown;
    an empty iterable means the scenario explicitly contains no active
    repeaters. Only the listed IDs are screened. Historical connectivity graph
    evidence is not used to establish activity or backhaul.

    Cell and path limits can be lowered but not raised above this module's
    hard caps. The supplied/shared terrain budget and monotonic deadline are
    reused by every path evaluation. A grid exceeding ``max_cells`` is
    rejected by the grid generator before path work starts. Optional
    ``dem_resolution_m`` is forwarded to the grid generator for its resolution
    compatibility check.
    ``existing_state_cache`` is an optional mutable, request-scoped cache. It
    reuses baseline cell states only when grid coordinates, active repeater
    configuration, radio assumptions, and terrain source match.
    """
    max_cells = _valid_limit(max_cells, "max_cells", MAX_ASSESSMENT_CELLS)
    max_path_evaluations = _valid_limit(
        max_path_evaluations,
        "max_path_evaluations",
        MAX_PATH_EVALUATIONS,
    )
    if direction not in _DIRECTIONS:
        raise ValueError(f"direction must be one of {_DIRECTIONS}")
    if deadline is not None:
        deadline = _finite_number("deadline", deadline)

    catalog = _bounded_records(existing_repeaters, "existing_repeaters")
    active_ids = _active_ids(active_repeater_ids)
    if active_ids is not None:
        missing_ids = sorted(set(active_ids) - set(catalog))
        if missing_ids:
            raise ValueError(
                "active_repeater_ids references missing directory entries"
            )
    selected_repeaters = (
        []
        if active_ids is None
        else [catalog[repeater_id] for repeater_id in active_ids]
    )
    candidate = _repeater_record(
        proposed_repeater, "proposed_repeater", require_id=False
    )
    receiver_height = _finite_number(
        "receiver_antenna_height_m", receiver_antenna_height_m
    )
    if receiver_height < 0:
        raise ValueError("receiver_antenna_height_m must not be negative")
    if receiver_radio_profile is not None and not isinstance(
        receiver_radio_profile, (Mapping, RadioPathParameters)
    ):
        raise TypeError(
            "receiver_radio_profile must be a mapping, RadioPathParameters, or None"
        )
    if datasets is not None and not isinstance(datasets, (list, tuple)):
        raise TypeError("datasets must be a list or tuple of raster datasets")
    if terrain_evaluator is not None and not callable(terrain_evaluator):
        raise TypeError("terrain_evaluator must be callable")
    if terrain_evaluator is not None and datasets is not None:
        raise ValueError("supply datasets or terrain_evaluator, not both")

    grid = generate_coverage_grid(
        boundary,
        cell_size_m,
        max_cells=max_cells,
        dem_resolution_m=dem_resolution_m,
        include_geometry=True,
    )
    if existing_state_cache is not None:
        if not isinstance(existing_state_cache, MutableMapping):
            raise TypeError("existing_state_cache must be a mutable mapping")
    cache_signature = (
        tuple(
            (
                cell["cell_id"],
                cell["sample_point"]["lat"],
                cell["sample_point"]["lon"],
            )
            for cell in grid["cells"]
        ),
        active_ids,
        tuple(
            (
                repeater["repeater_id"],
                repeater["coordinates"],
                repeater["antenna_height_m"],
                _cache_value(repeater["radio_profile"]),
            )
            for repeater in selected_repeaters
        ),
        receiver_height,
        _cache_value(receiver_radio_profile),
        radio_frequency_mhz,
        fresnel_clearance_fraction,
        required_link_margin_db,
        direction,
        tuple(id(dataset) for dataset in (datasets or ())),
        id(terrain_evaluator) if terrain_evaluator is not None else None,
    )
    baseline_state_cache = None
    if existing_state_cache is not None:
        baseline_state_cache = existing_state_cache.setdefault(
            cache_signature, {}
        )
        if not isinstance(baseline_state_cache, MutableMapping):
            raise TypeError("existing_state_cache context must be a mutable mapping")
    active_budget = budget if budget is not None else create_terrain_work_budget()
    initial_work_units = getattr(active_budget, "remaining", None)
    path_evaluations = 0
    existing_state_cache_hits = 0
    path_evaluations_by_role = Counter()
    path_reason_counts = {
        "failure": Counter(),
        "unknown": Counter(),
        "unassessed": Counter(),
    }
    path_local_limit_counts = Counter()
    assessment_reason_counts = Counter()
    computation_limit_status = None

    def stop_for(reason):
        nonlocal computation_limit_status
        if computation_limit_status is None:
            computation_limit_status = reason

    def can_evaluate():
        if path_evaluations >= max_path_evaluations:
            stop_for("path_evaluation_limit")
            return False
        if deadline is not None and time.monotonic() >= deadline:
            stop_for("deadline_exhausted")
            return False
        remaining = getattr(active_budget, "remaining", None)
        if isinstance(remaining, (int, float)) and remaining <= 0:
            stop_for("terrain_work_budget_exhausted")
            return False
        return True

    area_cache = {}
    area_attempted = set()

    def evaluate_path(
        role,
        first_record,
        second_coordinates,
        second_height,
        second_profile,
    ):
        nonlocal path_evaluations
        if not can_evaluate():
            return None
        path_evaluations += 1
        path_evaluations_by_role[role] += 1
        from rf.crc_engine_config import (native_area_results, prepare_native_area,
                                       native_area_enabled, native_grid_enabled)
        area_key = (tuple(first_record["coordinates"]), first_record["antenna_height_m"],
                    second_height, radio_frequency_mhz)
        eligible = role == "proposed_to_cell" or (role == "existing_to_cell" and
                    native_grid_enabled())
        if (eligible and area_key not in area_attempted and len(area_attempted) < 8
                and terrain_evaluator is None and native_area_enabled()):
            area_attempted.add(area_key)
            if len(grid["cells"]) <= max_path_evaluations - path_evaluations + 1:
                area_cache[area_key] = prepare_native_area(
                    first_record["coordinates"], first_record["antenna_height_m"],
                    second_height, radio_frequency_mhz,
                    [(c["sample_point"]["lat"], c["sample_point"]["lon"]) for c in grid["cells"]],
                    active_budget, deadline)
        with native_area_results(area_cache.get(area_key) if eligible else None):
            result = screen_radio_path(
                transmitter_coordinates=first_record["coordinates"],
                receiver_coordinates=second_coordinates,
                transmitter_antenna_height_m=first_record["antenna_height_m"],
                receiver_antenna_height_m=second_height,
                radio_frequency_mhz=radio_frequency_mhz,
                transmitter_radio_profile=first_record["radio_profile"],
                receiver_radio_profile=second_profile,
                required_link_margin_db=required_link_margin_db,
                fresnel_clearance_fraction=fresnel_clearance_fraction,
                direction=direction,
                network_assumptions_available=True,
                datasets=datasets,
                terrain_evaluator=terrain_evaluator,
                budget=active_budget,
                deadline=deadline,
            )
        for result_key, count_key in (
            ("failure_reasons", "failure"),
            ("unknown_reasons", "unknown"),
            ("unassessed_reasons", "unassessed"),
        ):
            for reason in result[result_key]:
                path_reason_counts[count_key][reason] += 1
        terrain_reason = result.get("terrain_failure_reason")
        if terrain_reason == "sample_limit_exhausted":
            path_local_limit_counts[terrain_reason] += 1
        if terrain_reason in ("deadline_exhausted", "work_budget_exhausted"):
            stop_for(terrain_reason)
        return result

    crc_mode = os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812"
    existing_margins = {}

    def existing_cell_state(cell_id, sample_coordinates):
        nonlocal existing_state_cache_hits
        if baseline_state_cache is not None and cell_id in baseline_state_cache:
            cached_state = baseline_state_cache[cell_id]
            if crc_mode and isinstance(cached_state, tuple):
                cached_state, existing_margins[cell_id] = cached_state
            if cached_state not in _STATES:
                raise ValueError("existing_state_cache contains an invalid cell state")
            existing_state_cache_hits += 1
            return cached_state
        initial_computation_limit_status = computation_limit_status
        if active_ids is None:
            assessment_reason_counts["active_repeater_scenario_not_supplied"] += 1
            state = "unknown"
        elif not selected_repeaters:
            state = "fail"
        else:
            states = []
            margins = []
            for repeater in selected_repeaters:
                result = evaluate_path(
                    "existing_to_cell",
                    repeater,
                    sample_coordinates,
                    receiver_height,
                    receiver_radio_profile,
                )
                if result is None:
                    state = "unassessed"
                    break
                states.append(result["state"])
                margin = result.get("minimum_link_margin_db")
                if result["state"] == "pass" and isinstance(margin, (int, float)) and math.isfinite(margin):
                    margins.append(margin)
                if result["state"] == "pass" and not crc_mode:
                    state = "pass"
                    break
                if computation_limit_status is not None:
                    state = "unassessed"
                    break
            else:
                state = _classify_paths(states)
                if crc_mode and margins and all(x in ("pass", "fail") for x in states):
                    existing_margins[cell_id] = max(margins)
        if (
            baseline_state_cache is not None
            and computation_limit_status == initial_computation_limit_status
            and (os.environ.get("RF_CRC_ENGINE") != "full" or state in ("pass", "fail"))
        ):
            baseline_state_cache[cell_id] = (state, existing_margins.get(cell_id)) if crc_mode else state
        return state

    grid_cells = grid["cells"]
    cells = [None] * len(grid_cells)
    order = _spatially_balanced_cell_order(grid_cells)
    if manual_origin is not None:
        # Interleave distance bands; start with nearby cells, then sample all directions.
        def distance_band(i):
            point = grid_cells[i]["sample_point"]
            return int(math.hypot(point["lat"]-manual_origin[0],
                (point["lon"]-manual_origin[1])*math.cos(math.radians(manual_origin[0]))) * 111.195 / 12)
        bands = {}
        for i in order:
            bands.setdefault(distance_band(i), []).append(i)
        order = [band[j] for j in range(max(map(len, bands.values()), default=0))
                 for _, band in sorted(bands.items()) if j < len(band)]
    for cell_index in order:
        grid_cell = grid_cells[cell_index]
        proposed_margin = None
        if computation_limit_status is not None:
            if active_ids is None:
                existing_state = "unknown"
                assessment_reason_counts[
                    "active_repeater_scenario_not_supplied"
                ] += 1
            elif not selected_repeaters:
                existing_state = "fail"
            else:
                existing_state = "unassessed"
                assessment_reason_counts[computation_limit_status] += 1
            local_state = "unassessed"
            assessment_reason_counts[computation_limit_status] += 1
        else:
            sample_point = grid_cell["sample_point"]
            sample_coordinates = (sample_point["lat"], sample_point["lon"])
            existing_state = existing_cell_state(
                grid_cell["cell_id"], sample_coordinates
            )
            if computation_limit_status is not None:
                if active_ids is not None and selected_repeaters:
                    assessment_reason_counts[computation_limit_status] += 1
                local_state = "unassessed"
                assessment_reason_counts[computation_limit_status] += 1
            else:
                result = evaluate_path(
                    "proposed_to_cell",
                    candidate,
                    sample_coordinates,
                    receiver_height,
                    receiver_radio_profile,
                )
                if result is None:
                    local_state = "unassessed"
                    assessment_reason_counts[computation_limit_status] += 1
                else:
                    local_state = result["state"]
                    proposed_margin = result.get("minimum_link_margin_db")
                    if computation_limit_status is not None:
                        assessment_reason_counts[computation_limit_status] += 1
        cells[cell_index] = {
            "cell_id": grid_cell["cell_id"],
            "area_m2": grid_cell["area_m2"],
            "sample_point": dict(grid_cell["sample_point"]),
            "geometry": grid_cell["geometry"],
            "existing_state": existing_state,
            "proposed_local_state": local_state,
            "proposed_minimum_link_margin_db": proposed_margin,
            "existing_best_link_margin_db": existing_margins.get(grid_cell["cell_id"]),
        }

    preferred_backhaul_id = None
    backhaul_reasons = Counter()
    if manual_backhaul is not None:
        backhaul_state = manual_backhaul["state"]
        preferred_backhaul_id = manual_backhaul["preferred_repeater_id"]
        backhaul_reasons.update(manual_backhaul.get("reason_counts", {}))
    elif active_ids is None:
        backhaul_state = "unknown"
        backhaul_reasons["active_repeater_scenario_not_supplied"] += 1
    elif not selected_repeaters:
        backhaul_state = "fail"
        backhaul_reasons["no_active_backhaul_targets"] += 1
    elif computation_limit_status is not None:
        backhaul_state = "unassessed"
        backhaul_reasons[computation_limit_status] += 1
    else:
        backhaul_states = []
        for repeater in selected_repeaters:
            result = evaluate_path(
                "candidate_backhaul",
                candidate,
                repeater["coordinates"],
                repeater["antenna_height_m"],
                repeater["radio_profile"],
            )
            if result is None:
                backhaul_states.append("unassessed")
                backhaul_reasons[computation_limit_status] += 1
                break
            backhaul_states.append(result["state"])
            reason_key = {
                "fail": "failure_reasons",
                "unknown": "unknown_reasons",
                "unassessed": "unassessed_reasons",
            }.get(result["state"])
            if reason_key is not None:
                backhaul_reasons.update(result[reason_key])
            if result["state"] == "pass":
                preferred_backhaul_id = repeater["repeater_id"]
                break
            if computation_limit_status is not None:
                backhaul_states.append("unassessed")
                backhaul_reasons[computation_limit_status] += 1
                break
        backhaul_state = _classify_paths(backhaul_states)

    for cell in cells:
        cell["proposed_network_connected_state"] = _connected_state(
            cell["proposed_local_state"], backhaul_state
        )

    # Keep physical overlap separate from useful signal improvement.
    for cell in cells:
        old = cell["existing_best_link_margin_db"]
        new = cell["proposed_minimum_link_margin_db"]
        delta = None
        if crc_mode and cell["existing_state"] == "pass" and cell["proposed_local_state"] == "pass" and old is not None and new is not None:
            delta = new - old
        cell["predicted_margin_improvement_db"] = delta
    improvement_area = math.fsum(c["area_m2"] for c in cells
        if c["predicted_margin_improvement_db"] is not None
        and c["predicted_margin_improvement_db"] >= 3)

    local_gain = aggregate_coverage_gain(
        _mapping_for_gain(cells, "proposed_local_state")
    )
    network_gain = aggregate_coverage_gain(
        _mapping_for_gain(cells, "proposed_network_connected_state")
    )

    if backhaul_state == "pass":
        network_additional_area = network_gain["additional_area_m2"]
        network_unresolved_candidate_area = (
            network_gain["candidate_pass_existing_unresolved_area_m2"]
        )
        network_gain_status = "conditional"
    elif backhaul_state == "fail":
        network_additional_area = 0.0
        network_unresolved_candidate_area = 0.0
        network_gain_status = "not_connected"
    else:
        network_additional_area = None
        network_unresolved_candidate_area = math.fsum(
            cell["area_m2"]
            for cell in cells
            if cell["proposed_local_state"] == "pass"
            and cell["existing_state"] != "pass"
        )
        network_gain_status = (
            "unassessed" if backhaul_state == "unassessed" else "unresolved"
        )

    state_counts = {
        scenario: {
            state: sum(cell[key] == state for cell in cells)
            for state in _STATES
        }
        for scenario, key in (
            ("existing", "existing_state"),
            ("proposed_local", "proposed_local_state"),
            ("proposed_network_connected", "proposed_network_connected_state"),
        )
    }
    return {
        "status": "partial" if computation_limit_status is not None else "available",
        "result_type": "conditional_modelled_screening_estimate",
        "signal_improvement_overlap_area_m2": improvement_area if crc_mode else None,
        "signal_improvement_min_db": 3 if crc_mode else None,
        "total_assessment_area_m2": grid["grid_area_m2"],
        "grid_boundary_area_m2": grid["boundary_area_m2"],
        "grid_area_conservation_error_m2": grid[
            "area_conservation_error_m2"
        ],
        "existing_scenario_pass_area_m2": (
            local_gain["existing_modelled_pass_area_m2"]
        ),
        "proposed_local_pass_area_m2": (
            local_gain["proposed_repeater_pass_area_m2"]
        ),
        "existing_proposed_overlap_area_m2": local_gain["overlap_area_m2"],
        "definite_modelled_additional_local_area_m2": (
            local_gain["additional_area_m2"]
        ),
        "unresolved_candidate_pass_area_m2": (
            local_gain["candidate_pass_existing_unresolved_area_m2"]
        ),
        "candidate_pass_existing_unknown_area_m2": (
            local_gain["candidate_pass_existing_unknown_area_m2"]
        ),
        "candidate_pass_existing_unassessed_area_m2": (
            local_gain["candidate_pass_existing_unassessed_area_m2"]
        ),
        "existing_unknown_area_m2": local_gain["existing_unknown_area_m2"],
        "existing_unassessed_area_m2": local_gain["existing_unassessed_area_m2"],
        "proposed_local_unknown_area_m2": local_gain[
            "proposed_unknown_area_m2"
        ],
        "proposed_local_unassessed_area_m2": local_gain[
            "proposed_unassessed_area_m2"
        ],
        "candidate_backhaul": {
            "state": backhaul_state,
            "preferred_repeater_id": preferred_backhaul_id,
            "target_count": len(selected_repeaters),
            "screened_target_count": path_evaluations_by_role[
                "candidate_backhaul"
            ],
            "reason_counts": dict(sorted(backhaul_reasons.items())),
            "historical_graph_used_as_active_backhaul_evidence": False,
        },
        "conditional_network_connected_additional_area_m2": (
            network_additional_area
        ),
        "network_connected_unresolved_candidate_area_m2": (
            network_unresolved_candidate_area
        ),
        "network_connected_gain_status": network_gain_status,
        "network_connected_coverage": network_gain,
        "local_coverage": local_gain,
        "cell_count": len(cells),
        "sample_count": len(grid_cells),
        "terrain_work_units_consumed": (
            initial_work_units - active_budget.remaining
            if isinstance(initial_work_units, int)
            and isinstance(getattr(active_budget, "remaining", None), int)
            else None
        ),
        "terrain_work_units_remaining": getattr(active_budget, "remaining", None),
        "screened_sample_count": path_evaluations_by_role["proposed_to_cell"],
        "path_evaluations": path_evaluations,
        "existing_state_cache_hits": existing_state_cache_hits,
        "path_evaluations_by_role": dict(sorted(path_evaluations_by_role.items())),
        "cell_state_counts": state_counts,
        "per_reason_diagnostic_counts": {
            "screening": {
                state: dict(sorted(counts.items()))
                for state, counts in path_reason_counts.items()
            },
            "assessment": dict(sorted(assessment_reason_counts.items())),
        },
        "computation_limits": {
            "status": computation_limit_status or "not_reached",
            "max_cells": max_cells,
            "max_path_evaluations": max_path_evaluations,
            "path_evaluations": path_evaluations,
            "terrain_work_remaining": getattr(active_budget, "remaining", None),
            "deadline_is_monotonic_time": deadline is not None,
            "per_path_limit_counts": dict(sorted(path_local_limit_counts.items())),
        },
        "grid": {
            key: value
            for key, value in grid.items()
            if key != "cells"
        },
        "cells": cells,
        "assumptions": [
            (
                "Coverage pass/fail states are conditional model-screening "
                "results, not communication outcomes."
            ),
            "Only explicitly selected active_repeater_ids form the existing-network scenario.",
            (
                "Selected existing repeaters are treated as active scenario "
                "members; their own network connectivity is not independently verified."
            ),
            (
                "An absent active repeater scenario is unknown; an explicit "
                "empty active set models zero existing repeaters."
            ),
            "Candidate local coverage is independent of candidate backhaul.",
            (
                "Network-connected candidate coverage requires a separately "
                "passing direct candidate-to-selected-repeater path."
            ),
            "Backhaul is not inferred from historical connectivity graph edges.",
            (
                "The supplied receiver profile and radio parameters are "
                "assumed to represent the assessed radio configuration."
            ),
            (
                "A conditional pass uses configured scenario assumptions only "
                "and does not establish that the proposed or existing "
                "repeater is operational."
            ),
            (
                "Terrain, Fresnel, path-loss, and link-margin assumptions are "
                "those of rf/coverage_screening.py."
            ),
            "Assessment-cell sample points carry their clipped cell areas as weights.",
        ],
        "confirmed_coverage_or_ack_probability": False,
    }
