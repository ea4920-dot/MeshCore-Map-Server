"""Cache invariants independent of optional Rasterio test fixtures."""
import sys
from types import ModuleType
from unittest.mock import patch

import numpy as np

from rf.terrain_window_sampler import _cached_cell, sample_missed_cells, WINDOW_CACHE_BYTES


class Window:
    def __init__(self, col_off, row_off, width, height):
        self.col_off, self.row_off = col_off, row_off
        self.width, self.height = width, height


class Budget:
    pass


class Reader:
    width = height = 512

    def __init__(self):
        self.values = np.arange(512 * 512, dtype="float32").reshape(512, 512)
        self.read_calls = 0

    def read(self, band, window, masked=False):
        self.read_calls += 1
        return self.values[
            window.row_off:window.row_off + window.height,
            window.col_off:window.col_off + window.width,
        ]

    def sample(self, points):
        for col, row in points:
            yield [self.values[int(row), int(col)]]


def test_request_local_tile_reuse_and_bounded_memory():
    fake_windows = ModuleType("rasterio.windows")
    fake_windows.Window = Window
    fake_rasterio = ModuleType("rasterio")
    reader, budget = Reader(), Budget()
    with patch.dict(sys.modules, {"rasterio": fake_rasterio, "rasterio.windows": fake_windows}):
        assert _cached_cell(reader, 0, 0, budget) == 0
        assert _cached_cell(reader, 127, 127, budget) == reader.values[127, 127]
        assert reader.read_calls == 1
        assert _cached_cell(reader, 128, 128, budget) == reader.values[128, 128]
        assert reader.read_calls == 2
        assert budget.terrain_window_cache_bytes <= WINDOW_CACHE_BYTES


def test_non_rasterio_reader_uses_original_point_sampling():
    misses = {(1, 0, 0): (0, 0, [0]), (1, 0, 1): (1, 0, [1])}
    reader = Reader()
    assert list(sample_missed_cells(reader, misses, Budget())) == [0, 1]
    assert reader.read_calls == 0
