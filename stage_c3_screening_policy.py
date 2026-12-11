"""Bounded C3 preliminary screening resolution policy.

This changes *only* the preliminary site-ranking grid for areas larger than
180 km2. Selected-site 1 km inspections, terrain LOS, RF path maths, and
coverage comparison API requests are unchanged.

The policy trades spatial resolution for a smaller number of RF path samples.
Predictions on different grid resolutions are not numerically interchangeable.
"""

LEGACY_TARGET_CELLS = 180
WIDE_AREA_TARGET_CELLS = 72
WIDE_AREA_THRESHOLD_KM2 = 180.0


def target_screening_cells(area_km2):
    """Return a bounded deterministic target; never depend on observations."""
    if isinstance(area_km2, bool) or not isinstance(area_km2, (int, float)):
        raise ValueError('area_km2 must be numeric')
    import math
    if not math.isfinite(area_km2) or area_km2 <= 0:
        raise ValueError('area_km2 must be positive and finite')
    return (LEGACY_TARGET_CELLS if area_km2 <= WIDE_AREA_THRESHOLD_KM2
            else WIDE_AREA_TARGET_CELLS)


def screening_policy_name(area_km2):
    return ('legacy_1km_or_bounded_grid' if area_km2 <= WIDE_AREA_THRESHOLD_KM2
            else 'budget_aware_wide_area_coarse_grid')
