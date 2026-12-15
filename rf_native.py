"""Optional Rust LOS numerical kernel; Python remains the reference engine.

RF_NUMERIC_ENGINE=python (default) keeps the original implementation.
RF_NUMERIC_ENGINE=auto uses Rust when the extension is installed.
RF_NUMERIC_ENGINE=rust requires the extension, failing visibly if absent.
No terrain data, RF budgets or DEM handles cross this interface.
"""

import importlib
import math
import os
import time


def native_los_profile(
    fractions, elevations, distance_m, first_height, second_height,
    frequency_mhz, required_clearance_fraction, calculate_fresnel,
    curvature_radius, budget, deadline,
):
    mode = os.environ.get('RF_NUMERIC_ENGINE', 'python').lower()
    if mode == 'python':
        return None
    if mode not in ('auto', 'rust'):
        raise ValueError('RF_NUMERIC_ENGINE must be python, auto or rust')
    try:
        native = importlib.import_module('_meshcore_rf_native')
    except ImportError:
        if mode == 'auto':
            return None
        raise RuntimeError('RF_NUMERIC_ENGINE=rust requires the built _meshcore_rf_native extension') from None

    # Original budget accounting, DEM sampling, and input validation already ran.
    # Native work checks a monotonic elapsed-time budget; the Python budget owns
    # the final deadline classification. None means no deadline.
    remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
    if not budget.check_deadline(deadline):
        return {
            'geometric_los': None,
            'fresnel_status': 'unassessed',
            'minimum_fresnel_clearance_m': None,
            'minimum_fresnel_clearance_ratio': None,
            'terrain_failure_reason': budget.last_failure_reason,
        }
    status, min_m, min_ratio = native.evaluate_profile(
        fractions, elevations, distance_m, first_height, second_height,
        frequency_mhz, bool(calculate_fresnel), curvature_radius, remaining,
    )
    if status == 'deadline' or not budget.check_deadline(deadline):
        budget.mark_unassessed('deadline_exhausted')
        return {
            'geometric_los': None,
            'fresnel_status': 'unassessed',
            'minimum_fresnel_clearance_m': None,
            'minimum_fresnel_clearance_ratio': None,
            'terrain_failure_reason': budget.last_failure_reason,
        }
    if status == 'blocked':
        return {
            'geometric_los': False,
            'fresnel_status': 'geometric_los_blocked',
            'minimum_fresnel_clearance_m': None,
            'minimum_fresnel_clearance_ratio': None,
            'terrain_failure_reason': None,
        }
    if status != 'clear':
        raise RuntimeError(f'Unknown native RF result: {status!r}')
    if min_ratio is None:
        fresnel_status = 'unassessed'
    elif min_ratio >= required_clearance_fraction:
        fresnel_status = 'sufficient_fresnel_clearance'
    else:
        fresnel_status = 'insufficient_fresnel_clearance'
    return {
        'geometric_los': True,
        'fresnel_status': fresnel_status,
        'minimum_fresnel_clearance_m': min_m,
        'minimum_fresnel_clearance_ratio': min_ratio,
        'terrain_failure_reason': None,
    }


def geometry_pixels(inverse, xs, ys):
    """Opt-in native affine batch; preserve portable reference fallback."""
    if os.environ.get('RF_NATIVE_GEOMETRY') == '1' and len(xs) <= 2048:
        try:
            native = importlib.import_module('_meshcore_rf_native')
            fn = native.affine_pixels
        except (ImportError, AttributeError):
            pass
        else:
            return fn(xs, ys, inverse.a, inverse.b, inverse.c,
                      inverse.d, inverse.e, inverse.f)
    return [inverse @ (x, y) for x, y in zip(xs, ys)]
