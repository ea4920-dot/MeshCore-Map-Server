"""Aggregate precomputed screening states into area-weighted coverage deltas.

This module does not model terrain, radio links, repeater activity, or packet
delivery. ``pass`` and ``fail`` are supplied model-screening states; unknown
and unassessed states are never converted to failures.
"""

import math
from collections.abc import Iterable, Mapping

MAX_COVERAGE_GAIN_CELLS = 100_000
MAX_CELL_ID_LENGTH = 256
_STATES = ("pass", "fail", "unknown", "unassessed")
_MAX_CELL_ID_INTEGER = (1 << 63) - 1


def _cell_id(value):
    if isinstance(value, str):
        if not value.strip() or len(value) > MAX_CELL_ID_LENGTH:
            raise ValueError(
                f"cell_id must be non-empty and at most {MAX_CELL_ID_LENGTH} characters"
            )
        return value
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and -_MAX_CELL_ID_INTEGER - 1 <= value <= _MAX_CELL_ID_INTEGER
    ):
        return value
    if isinstance(value, (tuple, list)):
        if not 1 <= len(value) <= 8:
            raise ValueError("composite cell_id must contain 1 to 8 parts")
        parts = []
        for part in value:
            if isinstance(part, str):
                if not part.strip() or len(part) > MAX_CELL_ID_LENGTH:
                    raise ValueError("composite cell_id parts must be non-empty strings")
            elif not (
                isinstance(part, int)
                and not isinstance(part, bool)
                and -_MAX_CELL_ID_INTEGER - 1
                <= part
                <= _MAX_CELL_ID_INTEGER
            ):
                raise ValueError(
                    "composite cell_id parts must be strings or signed 64-bit integers"
                )
            parts.append(part)
        return tuple(parts)
    raise ValueError(
        "cell_id must be a non-empty string, signed 64-bit integer, or "
        "a 1-to-8-part string/integer sequence"
    )


def _area_m2(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("area_m2 must be a positive finite number")
    try:
        area = float(value)
    except (OverflowError, ValueError):
        raise ValueError("area_m2 must be a positive finite number") from None
    if not math.isfinite(area) or area <= 0:
        raise ValueError("area_m2 must be a positive finite number")
    return area


def _sum_areas(values):
    try:
        total = math.fsum(sorted(values))
    except OverflowError:
        raise ValueError("aggregated area_m2 exceeds the finite numeric range") from None
    if not math.isfinite(total):
        raise ValueError("aggregated area_m2 exceeds the finite numeric range")
    return total


def aggregate_coverage_gain(cells):
    """Return bounded area totals for existing/proposed cell screening states.

    Each input mapping requires ``cell_id``, positive ``area_m2``,
    ``existing_state``, and ``proposed_state``. IDs may be strings, signed
    64-bit integers, or short sequences of those types. The returned joint
    state table has a fixed order and contains no input cell records.

    When calculating the combined post-proposal state, any ``pass`` is a
    definite pass, two ``fail`` states are a definite fail, and all other
    combinations are unresolved. Unknown and unassessed causes are reported
    separately and may overlap within unresolved area.
    """
    if isinstance(cells, (str, bytes, Mapping)) or not isinstance(cells, Iterable):
        raise TypeError("cells must be an iterable of assessment-cell mappings")

    seen_ids = set()
    counts = {
        (existing, proposed): 0
        for existing in _STATES
        for proposed in _STATES
    }
    areas = {
        (existing, proposed): []
        for existing in _STATES
        for proposed in _STATES
    }

    for index, cell in enumerate(cells):
        if index >= MAX_COVERAGE_GAIN_CELLS:
            raise ValueError(
                f"cells exceeds the {MAX_COVERAGE_GAIN_CELLS} item limit"
            )
        if not isinstance(cell, Mapping):
            raise TypeError(f"cell at index {index} must be a mapping")
        required = ("cell_id", "area_m2", "existing_state", "proposed_state")
        if any(name not in cell for name in required):
            raise ValueError(
                f"cell at index {index} must contain cell_id, area_m2, "
                "existing_state, and proposed_state"
            )

        cell_id = _cell_id(cell["cell_id"])
        if cell_id in seen_ids:
            raise ValueError(f"duplicate cell_id at index {index}")
        seen_ids.add(cell_id)

        area = _area_m2(cell["area_m2"])
        existing = cell["existing_state"]
        proposed = cell["proposed_state"]
        if existing not in _STATES:
            raise ValueError(f"invalid existing_state at index {index}")
        if proposed not in _STATES:
            raise ValueError(f"invalid proposed_state at index {index}")

        state_pair = (existing, proposed)
        counts[state_pair] += 1
        areas[state_pair].append(area)

    joint_areas = {
        state_pair: _sum_areas(values)
        for state_pair, values in areas.items()
    }

    def area_for(predicate):
        return _sum_areas(
            joint_areas[state_pair]
            for state_pair in joint_areas
            if predicate(*state_pair)
        )

    total_area = area_for(lambda _existing, _proposed: True)
    existing_pass_area = area_for(lambda existing, _proposed: existing == "pass")
    proposed_pass_area = area_for(lambda _existing, proposed: proposed == "pass")
    additional_area = area_for(
        lambda existing, proposed: existing == "fail" and proposed == "pass"
    )
    overlap_area = area_for(
        lambda existing, proposed: existing == "pass" and proposed == "pass"
    )
    candidate_pass_existing_unknown_area = area_for(
        lambda existing, proposed: existing == "unknown" and proposed == "pass"
    )
    candidate_pass_existing_unassessed_area = area_for(
        lambda existing, proposed: existing == "unassessed" and proposed == "pass"
    )

    def combined_state(existing, proposed):
        if existing == "pass" or proposed == "pass":
            return "pass"
        if existing == "fail" and proposed == "fail":
            return "fail"
        return "unresolved"

    after_pass_area = area_for(
        lambda existing, proposed: combined_state(existing, proposed) == "pass"
    )
    after_fail_area = area_for(
        lambda existing, proposed: combined_state(existing, proposed) == "fail"
    )
    after_unresolved_area = area_for(
        lambda existing, proposed: combined_state(existing, proposed) == "unresolved"
    )
    after_unresolved_unknown_cause_area = area_for(
        lambda existing, proposed: (
            combined_state(existing, proposed) == "unresolved"
            and (existing == "unknown" or proposed == "unknown")
        )
    )
    after_unresolved_unassessed_cause_area = area_for(
        lambda existing, proposed: (
            combined_state(existing, proposed) == "unresolved"
            and (
                existing == "unassessed"
                or proposed == "unassessed"
            )
        )
    )

    joint_states = [
        {
            "existing_state": existing,
            "proposed_state": proposed,
            "cell_count": counts[(existing, proposed)],
            "area_m2": joint_areas[(existing, proposed)],
        }
        for existing in _STATES
        for proposed in _STATES
    ]
    return {
        "status": "available" if seen_ids else "empty",
        "cell_count": len(seen_ids),
        "total_assessed_domain_area_m2": total_area,
        "existing_modelled_pass_area_m2": existing_pass_area,
        "proposed_repeater_pass_area_m2": proposed_pass_area,
        "additional_area_m2": additional_area,
        "overlap_area_m2": overlap_area,
        "candidate_pass_existing_unknown_area_m2": (
            candidate_pass_existing_unknown_area
        ),
        "candidate_pass_existing_unassessed_area_m2": (
            candidate_pass_existing_unassessed_area
        ),
        "candidate_pass_existing_unresolved_area_m2": (
            _sum_areas((
                candidate_pass_existing_unknown_area,
                candidate_pass_existing_unassessed_area,
            ))
        ),
        "existing_unknown_area_m2": area_for(
            lambda existing, _proposed: existing == "unknown"
        ),
        "existing_unassessed_area_m2": area_for(
            lambda existing, _proposed: existing == "unassessed"
        ),
        "proposed_unknown_area_m2": area_for(
            lambda _existing, proposed: proposed == "unknown"
        ),
        "proposed_unassessed_area_m2": area_for(
            lambda _existing, proposed: proposed == "unassessed"
        ),
        "modelled_coverage_after_proposal": {
            "definite_pass_area_m2": after_pass_area,
            "definite_fail_area_m2": after_fail_area,
            "unresolved_area_m2": after_unresolved_area,
            "unresolved_with_unknown_state_area_m2": (
                after_unresolved_unknown_cause_area
            ),
            "unresolved_with_unassessed_state_area_m2": (
                after_unresolved_unassessed_cause_area
            ),
        },
        "joint_states": joint_states,
        "screening_states_are_confirmed_communication_outcomes": False,
    }
