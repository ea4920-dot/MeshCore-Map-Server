import random
import pytest
from affine import Affine
from rf.rf_native import geometry_pixels


def test_native_affine_exact(monkeypatch):
    native = pytest.importorskip('_meshcore_rf_native')
    assert hasattr(native, 'affine_pixels'), 'rebuild native extension'
    rng = random.Random(27)
    xs = [rng.uniform(-1e6, 1e6) for _ in range(2048)]
    ys = [rng.uniform(-1e6, 1e6) for _ in xs]
    for transform in (Affine(0.02, 0.003, -200, -0.001, -0.02, 500), Affine.identity()):
        monkeypatch.setenv('RF_NATIVE_GEOMETRY', '0')
        reference = geometry_pixels(transform, xs, ys)
        monkeypatch.setenv('RF_NATIVE_GEOMETRY', '1')
        assert geometry_pixels(transform, xs, ys) == reference
    assert 'portable' in native.cpu_geometry_features()
