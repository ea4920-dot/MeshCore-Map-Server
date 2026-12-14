"""Ensure the web C3 planner has a single, explicit, bounded resource policy."""
from stage_c3_planner_policy import (
    WEB_PER_OPTION_WORK_UNITS, WEB_TOTAL_WORK_UNITS, WEB_TOTAL_SECONDS,
    WEB_PER_OPTION_SECONDS, public_planner_budget,
)


def test_web_policy_preserves_existing_bounded_values():
    assert WEB_PER_OPTION_WORK_UNITS == 120_000
    assert WEB_TOTAL_WORK_UNITS == 2_000_000
    assert WEB_TOTAL_SECONDS == 30
    assert WEB_PER_OPTION_SECONDS == 10
    assert WEB_PER_OPTION_WORK_UNITS < WEB_TOTAL_WORK_UNITS


def test_policy_is_explanatory_and_not_client_configurable():
    policy = public_planner_budget()
    assert policy == {
        'per_option_work_units': 120_000,
        'total_work_units': 2_000_000,
        'total_seconds': 30,
        'per_option_seconds_max': 10,
        'independent_of_coverage_terrain_work_units': True,
    }
