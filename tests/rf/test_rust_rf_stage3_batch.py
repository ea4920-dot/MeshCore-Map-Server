"""Stage 3A numerical batch equivalence, ordering and bounds."""
import math
import pytest


def test_batch_matches_scalar_and_preserves_order():
    native = pytest.importorskip('_meshcore_rf_native')
    if not hasattr(native, 'evaluate_profiles_batch'):
        pytest.skip('Stage 3A native extension not yet rebuilt')
    profiles = []
    for i in range(24):
        fractions = [j / 200 for j in range(201)]
        elevations = [float(i % 5)] * 201
        if i % 4 == 0:
            elevations[100] += 15
        profiles.append((fractions, elevations, 1000.0 + i, 2.0, 2.0, 869.618, True, 6371008.8))
    actual = native.evaluate_profiles_batch(profiles)
    assert len(actual) == len(profiles)
    for profile, batch_result in zip(profiles, actual):
        scalar = native.evaluate_profile(*profile, None)
        assert batch_result[0] == scalar[0]
        for x, y in zip(batch_result[1:], scalar[1:]):
            assert (x is None and y is None) or math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-12)


def test_batch_rejects_invalid_or_excessive_work():
    native = pytest.importorskip('_meshcore_rf_native')
    if not hasattr(native, 'evaluate_profiles_batch'):
        pytest.skip('Stage 3A native extension not yet rebuilt')
    with pytest.raises(ValueError):
        native.evaluate_profiles_batch([([0.0], [0.0], 1000., 2., 2., 869., True, 6371008.)])
    with pytest.raises(ValueError):
        native.evaluate_profiles_batch([([0., 1.], [0., 0.], 1000., 2., 2., 869., True, 6371008.)] * 4097)
