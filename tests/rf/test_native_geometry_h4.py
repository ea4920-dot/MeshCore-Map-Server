import random
import pytest

def test_simd_exact(monkeypatch):
    native = pytest.importorskip('_meshcore_rf_native')
    rng = random.Random(19)
    for n in (0,1,2,3,4,5,17,2047,2048):
        xs = [rng.uniform(-1e6,1e6) for _ in range(n)]
        ys = [rng.uniform(-1e6,1e6) for _ in range(n)]
        args = (xs,ys,.02,.003,-200.,-.001,-.02,500.)
        monkeypatch.setenv('RF_GEOMETRY_SIMD','0')
        ref = native.affine_pixels(*args)
        assert native.geometry_backend() == 'portable'
        monkeypatch.setenv('RF_GEOMETRY_SIMD','1')
        features = native.cpu_geometry_features()
        assert native.geometry_backend() == ('avx2' if 'avx2' in features else 'neon' if 'neon' in features else 'portable')
        assert native.affine_pixels(*args) == ref
