"""Stage 2 Rust numerical LOS compatibility and safe opt-in tests."""
import math
import os
import sys
import types
from unittest.mock import patch

import pytest

from rf.rf_native import native_los_profile


class Budget:
    last_failure_reason = None
    def check_deadline(self, deadline):
        return True
    def mark_unassessed(self, reason):
        self.last_failure_reason = reason


def run(mode, elevations, *, fractions=(0.0, 0.5, 1.0), fresnel=True):
    with patch.dict(os.environ, {'RF_NUMERIC_ENGINE': mode}):
        return native_los_profile(
            list(fractions), list(elevations), 1000.0, 2.0, 2.0,
            869.618, 0.6, fresnel, 6371008.8, Budget(), None,
        )


def test_default_python_mode_is_fallback():
    assert run('python', (0.0, 0.0, 0.0)) is None


def test_rust_mode_missing_module_fails_visibly():
    with patch.dict(sys.modules, {'_meshcore_rf_native': None}):
        with pytest.raises(RuntimeError, match='requires the built'):
            run('rust', (0.0, 0.0, 0.0))


def test_auto_mode_without_extension_falls_back():
    with patch.dict(sys.modules, {'_meshcore_rf_native': None}):
        assert run('auto', (0.0, 0.0, 0.0)) is None


def test_native_wrapper_classifies_clear_blocked_and_unassessed():
    def fake(*args):
        return ('clear', 3.0, 0.9)
    with patch.dict(sys.modules, {'_meshcore_rf_native': types.SimpleNamespace(evaluate_profile=fake)}):
        assert run('rust', (0, 0, 0))['fresnel_status'] == 'sufficient_fresnel_clearance'
    with patch.dict(sys.modules, {'_meshcore_rf_native': types.SimpleNamespace(evaluate_profile=lambda *args: ('blocked', None, None))}):
        assert run('rust', (0, 0, 0))['geometric_los'] is False
    with patch.dict(sys.modules, {'_meshcore_rf_native': types.SimpleNamespace(evaluate_profile=lambda *args: ('clear', None, None))}):
        assert run('rust', (0, 0, 0), fresnel=False)['fresnel_status'] == 'unassessed'


def test_real_rust_kernel_matches_reference_numerical_loop():
    native = pytest.importorskip('_meshcore_rf_native')
    from planning.repeater_planner import _fresnel_radius_m
    for heights in [(0, 0, 0), (0, 8, 0), (5, 1, 5), (10, 2, 20)]:
        fractions = [i / 100 for i in range(101)]
        elevations = [float(heights[0]) + (float(heights[2]) - heights[0]) * f for f in fractions]
        elevations[50] += heights[1]
        result = native.evaluate_profile(
            fractions, elevations, 1000.0, 2.0, 2.0,
            869.618, True, 6371008.8, None,
        )
        min_m = min_ratio = None
        blocked = False
        for f, terrain in zip(fractions[1:-1], elevations[1:-1]):
            line_height = elevations[0] + 2.0 + (elevations[-1] + 2.0 - elevations[0] - 2.0) * f
            drop = 1000.0 * f * 1000.0 * (1 - f) / (2 * 6371008.8)
            if terrain > line_height - drop:
                blocked = True
                break
            clearance = line_height - drop - terrain
            radius = _fresnel_radius_m(1000.0, f, 869.618)
            if radius > 0:
                ratio = clearance / radius
                min_m = clearance if min_m is None else min(min_m, clearance)
                min_ratio = ratio if min_ratio is None else min(min_ratio, ratio)
        assert result[0] == ('blocked' if blocked else 'clear')
        if not blocked:
            assert math.isclose(result[1], min_m, abs_tol=1e-10)
            assert math.isclose(result[2], min_ratio, abs_tol=1e-10)
