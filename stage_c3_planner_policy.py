"""Single source of truth for the bounded public C3 planning request policy.

These values reproduce the existing production endpoint limits. Changing them
requires measured RF regression and deployment resource review.
"""

WEB_PER_OPTION_WORK_UNITS = 120_000
WEB_TOTAL_WORK_UNITS = 2_000_000
WEB_TOTAL_SECONDS = 30
WEB_PER_OPTION_SECONDS = 10  # enforced by assess_fixed_pool


def planner_work_limits():
    """Explicit server-side stress-test policy; never a request override."""
    import os
    if os.environ.get("RF_CRC_ENGINE") == "full" and os.environ.get("RF_CRC_NATIVE_STRESS") == "1":
        return 600_000, 10_000_000
    return WEB_PER_OPTION_WORK_UNITS, WEB_TOTAL_WORK_UNITS


def public_planner_budget():
    """Expose bounded policy as read-only diagnostics, not a client override."""
    per_option, total = planner_work_limits()
    return {
        'per_option_work_units': per_option,
        'total_work_units': total,
        'total_seconds': WEB_TOTAL_SECONDS,
        'per_option_seconds_max': WEB_PER_OPTION_SECONDS,
        'independent_of_coverage_terrain_work_units': True,
    }
