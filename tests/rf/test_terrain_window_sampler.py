"""Stage 1: byte-for-byte terrain cell equivalence and bounded cache checks."""
import math
import os
from unittest.mock import patch

import pytest

np = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
from rasterio.io import MemoryFile
from rasterio.transform import Affine
from rasterio.warp import transform

import planning.repeater_planner as planner
from rf.terrain_window_sampler import WINDOW_CACHE_BYTES, WINDOW_SIDE


def _dataset(values, *, transform_value=None, nodata=None):
    mem = MemoryFile()
    ds = mem.open(
        driver="GTiff", height=values.shape[0], width=values.shape[1],
        count=1, dtype="float32", crs="EPSG:27700",
        transform=transform_value or Affine(50, 0, 300000, 0, -50, 200000),
        nodata=nodata,
    )
    ds.write(values.astype("float32"), 1)
    ds.close()
    return mem, mem.open()


def _positions(ds, cells):
    points = [ds.transform @ (c + 0.5, r + 0.5) for r, c in cells]
    lons, lats = transform(ds.crs, "EPSG:4326", [p[0] for p in points], [p[1] for p in points])
    return list(zip(lats, lons))


def _run(datasets, points, mode):
    budget = planner._TerrainWorkBudget(maximum=1_000_000)
    with patch.dict(os.environ, {"RF_TERRAIN_SAMPLER": mode}):
        results = planner._sample_path_elevations(datasets, points, budget=budget)
    return results, budget


def test_window_sampling_matches_legacy_with_nodata_and_overlapping_tiles():
    a = np.arange(256 * 300, dtype="float32").reshape(256, 300)
    a[10, 10] = -9999
    a[130, 130] = np.nan
    b = np.full_like(a, 72)
    first_mem, first = _dataset(a, nodata=-9999)
    second_mem, second = _dataset(b, nodata=-9999)
    try:
        cells = [(0, 0), (10, 10), (130, 130), (127, 127), (128, 128),
                 (255, 299), (10, 10), (200, 50)]
        cells += [(i % 256, (i * 37) % 300) for i in range(1200)]
        points = _positions(first, cells)
        expected, _ = _run([first, second], points, "legacy")
        actual, budget = _run([first, second], points, "window")
        assert actual == expected
        assert actual[1] == 72.0 and actual[2] == 72.0
        assert budget.terrain_window_cache_bytes <= WINDOW_CACHE_BYTES
        assert len(budget.elevation_cell_cache) <= 32768
        assert budget.remaining == 1_000_000
    finally:
        first.close(); second.close(); first_mem.close(); second_mem.close()


def test_rotated_affine_sampling_matches_legacy():
    values = np.arange(140 * 150, dtype="float32").reshape(140, 150)
    transform_value = Affine(50, 4, 300000, 2, -50, 200000)
    mem, ds = _dataset(values, transform_value=transform_value)
    try:
        cells = [(i % 140, (i * 19) % 150) for i in range(500)]
        points = _positions(ds, cells)
        assert _run([ds], points, "window")[0] == _run([ds], points, "legacy")[0]
    finally:
        ds.close(); mem.close()


def test_window_cache_is_request_local_and_bounded():
    values = np.ones((768, 768), dtype="float32")
    mem, ds = _dataset(values)
    try:
        cells = [(i, j) for i in range(0, 768, 17) for j in range(0, 768, 19)]
        points = _positions(ds, cells)
        first, budget1 = _run([ds], points, "window")
        second, budget2 = _run([ds], points, "window")
        assert first == second
        assert budget1.terrain_window_cache is not budget2.terrain_window_cache
        assert budget1.terrain_window_cache_bytes <= WINDOW_CACHE_BYTES
        assert all(x == 1.0 for x in first)
    finally:
        ds.close(); mem.close()


def test_legacy_fallback_for_non_rasterio_readers():
    class FakeDataset:
        def sample(self, coordinates):
            for _ in coordinates:
                yield [42]
    from rf.terrain_window_sampler import sample_missed_cells
    misses = {(1, 0, 0): (0, 0, [0]), (1, 0, 1): (1, 0, [1])}
    assert list(sample_missed_cells(FakeDataset(), misses, planner._TerrainWorkBudget())) == [42, 42]
