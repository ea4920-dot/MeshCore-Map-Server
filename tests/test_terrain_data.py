import unittest
from unittest import mock

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

from location_lab import _sample_elevation
from repeater_planner import _los
from scripts.prepare_os_terrain50 import grid_square_origin, tile_bounds


def memory_tile(left, values, nodata=None):
    rows, columns = values.shape
    memory = MemoryFile()
    dataset = memory.open(
        driver="GTiff",
        width=columns,
        height=rows,
        count=1,
        dtype="float32",
        crs="EPSG:27700",
        transform=from_origin(left, 200100, 50, 50),
        nodata=nodata,
    )
    dataset.write(values.astype("float32"), 1)
    return memory, dataset


def wgs84(easting, northing):
    longitude, latitude = transform("EPSG:27700", "EPSG:4326", [easting], [northing])
    return latitude[0], longitude[0]


class TerrainDataTests(unittest.TestCase):
    def test_os_grid_reference_tile_bounds_match_british_national_grid(self):
        self.assertEqual(grid_square_origin("SO"), (300_000, 200_000))
        self.assertEqual(tile_bounds("SO00"), (300_000, 200_000, 310_000, 210_000))
        self.assertEqual(tile_bounds("SU19"), (410_000, 190_000, 420_000, 200_000))

    def test_elevation_sampling_crosses_a_tile_boundary(self):
        first_memory, first = memory_tile(300_000, np.full((2, 2), 125.0))
        second_memory, second = memory_tile(300_100, np.full((2, 2), 225.0))
        try:
            west = wgs84(300_075, 200_075)
            east = wgs84(300_125, 200_075)
            self.assertEqual(_sample_elevation([first, second], *west), 125.0)
            self.assertEqual(_sample_elevation([first, second], *east), 225.0)
        finally:
            first.close()
            second.close()
            first_memory.close()
            second_memory.close()

    def test_nodata_and_uncovered_locations_remain_unavailable(self):
        values = np.full((2, 2), -9999.0)
        memory, dataset = memory_tile(300_000, values, nodata=-9999)
        try:
            location = wgs84(300_025, 200_075)
            self.assertIsNone(_sample_elevation([dataset], *location))
            self.assertIsNone(_sample_elevation([], *location))
        finally:
            dataset.close()
            memory.close()

    def test_los_distinguishes_blocked_clear_and_unavailable_terrain(self):
        def blocked(_datasets, _lat, lon):
            return 250.0 if 0 < lon < 0.01 else 0.0

        with mock.patch("repeater_planner._sample_elevation", side_effect=blocked):
            self.assertFalse(_los([object()], (0, 0), (0, 0.02), 10, 10))
        with mock.patch("repeater_planner._sample_elevation", return_value=0.0):
            self.assertTrue(_los([object()], (0, 0), (0, 0.02), 10, 10))
        with mock.patch("repeater_planner._sample_elevation", return_value=None):
            self.assertIsNone(_los([object()], (0, 0), (0, 0.02), 10, 10))


if __name__ == "__main__":
    unittest.main()
