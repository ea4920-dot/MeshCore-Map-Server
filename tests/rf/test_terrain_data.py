import math
import unittest
from unittest import mock

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

from planning.location_lab import _sample_elevation
from planning.repeater_planner import _los
import planning.repeater_planner as planner
from scripts.prepare_os_terrain50 import grid_square_origin, tile_bounds


def memory_tile(
    left,
    values,
    nodata=None,
    *,
    top=200100,
    resolution=50,
    resolution_y=None,
    affine_transform=None,
):
    rows, columns = values.shape
    memory = MemoryFile()
    dataset = memory.open(
        driver="GTiff",
        width=columns,
        height=rows,
        count=1,
        dtype="float32",
        crs="EPSG:27700",
        transform=affine_transform or from_origin(
            left, top, resolution, resolution_y or resolution
        ),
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

    def test_request_scoped_elevation_cache_reuses_cells_and_preserves_nodata(self):
        values = np.array([[10, -9999, 30]], dtype="float32")
        memory, dataset = memory_tile(300_000, values, nodata=-9999)
        try:
            points = [wgs84(300_025, 200_075), wgs84(300_075, 200_075)]
            budget = planner._TerrainWorkBudget()
            first = planner._sample_path_elevations([dataset], points, budget=budget)
            self.assertEqual(first, [10.0, None])
            self.assertEqual(len(budget.elevation_cell_cache), 2)
            # A repeated request must not turn nodata into valid elevation.
            second = planner._sample_path_elevations([dataset], points, budget=budget)
            self.assertEqual(second, first)
            self.assertEqual(len(budget.elevation_cell_cache), 2)
            fresh = planner._TerrainWorkBudget()
            self.assertEqual(fresh.elevation_cell_cache, {})
        finally:
            dataset.close()
            memory.close()

    def test_los_distinguishes_blocked_clear_and_unavailable_terrain(self):
        values = np.zeros((20, 20), dtype="float32")
        values[0, 10] = 100.0
        memory, dataset = memory_tile(300_000, values)
        try:
            first = wgs84(300_025, 200_075)
            second = wgs84(300_975, 200_075)
            self.assertFalse(_los([dataset], first, second, 10, 10))
        finally:
            dataset.close()
            memory.close()

    def test_flat_terrain_is_clear_and_antenna_heights_change_obstruction_result(self):
        values = np.zeros((20, 20), dtype="float32")
        values[0, 10] = 15.0
        memory, dataset = memory_tile(300_000, values)
        try:
            first = wgs84(300_025, 200_075)
            second = wgs84(300_975, 200_075)
            self.assertFalse(_los([dataset], first, second, 5, 5))
            self.assertTrue(_los([dataset], first, second, 20, 20))

            dataset.write(np.zeros((20, 20), dtype="float32"), 1)
            self.assertTrue(_los([dataset], first, second, 5, 5))
        finally:
            dataset.close()
            memory.close()

    def test_fresnel_diagnostics_distinguish_geometric_and_zone_clearance(self):
        memory, dataset = memory_tile(300_000, np.zeros((20, 20)))
        try:
            first = wgs84(300_025, 200_075)
            second = wgs84(300_975, 200_075)
            flat_low_antennas = planner._los_analysis(
                [dataset], first, second, 4, 4
            )
            flat_high_antennas = planner._los_analysis(
                [dataset], first, second, 20, 20
            )
            zero_length = planner._los_analysis(
                [dataset], first, first, 4, 4
            )
            low_frequency = planner._los_analysis(
                [dataset],
                first,
                second,
                4,
                4,
                radio_frequency_mhz=200,
            )
            high_frequency = planner._los_analysis(
                [dataset],
                first,
                second,
                4,
                4,
                radio_frequency_mhz=2400,
            )

            self.assertTrue(flat_low_antennas["geometric_los"])
            self.assertEqual(
                flat_low_antennas["fresnel_status"],
                "insufficient_fresnel_clearance",
            )
            self.assertGreater(
                flat_low_antennas["minimum_fresnel_clearance_ratio"], 0
            )
            self.assertEqual(
                flat_high_antennas["fresnel_status"],
                "sufficient_fresnel_clearance",
            )
            self.assertEqual(
                low_frequency["fresnel_status"],
                "insufficient_fresnel_clearance",
            )
            self.assertEqual(
                high_frequency["fresnel_status"],
                "sufficient_fresnel_clearance",
            )
            self.assertEqual(
                low_frequency["geometric_los"],
                high_frequency["geometric_los"],
            )
            self.assertTrue(zero_length["geometric_los"])
            self.assertEqual(zero_length["fresnel_status"], "unassessed")
        finally:
            dataset.close()
            memory.close()

    def test_first_zone_radius_uses_path_length_and_frequency(self):
        radius_1km = planner._fresnel_radius_m(1000, 0.5, 869)
        radius_10km = planner._fresnel_radius_m(10_000, 0.5, 869)
        radius_1km_at_2_4ghz = planner._fresnel_radius_m(1000, 0.5, 2400)
        expected = math.sqrt(
            (planner.LIGHT_SPEED_M_S / (869 * 1_000_000))
            * 500
            * 500
            / 1000
        )
        self.assertAlmostEqual(radius_1km, expected)
        self.assertGreater(radius_10km, radius_1km)
        self.assertLess(radius_1km_at_2_4ghz, radius_1km)

    def test_narrow_midpath_ridge_remains_geometrically_blocked(self):
        values = np.zeros((20, 20), dtype="float32")
        values[0, 10] = 15
        memory, dataset = memory_tile(300_000, values)
        try:
            result = planner._los_analysis(
                [dataset],
                wgs84(300_025, 200_075),
                wgs84(300_975, 200_075),
                5,
                5,
            )
            self.assertFalse(result["geometric_los"])
            self.assertEqual(result["fresnel_status"], "geometric_los_blocked")
        finally:
            dataset.close()
            memory.close()

    def test_nodata_and_dem_boundaries_remain_unavailable(self):
        values = np.zeros((20, 20), dtype="float32")
        values[0, 10] = -9999.0
        memory, dataset = memory_tile(300_000, values, nodata=-9999)
        try:
            first = wgs84(300_025, 200_075)
            inside = wgs84(300_975, 200_075)
            outside = wgs84(301_100, 200_075)
            nodata_budget = planner._TerrainWorkBudget()
            self.assertIsNone(
                _los([dataset], first, inside, 10, 10, budget=nodata_budget)
            )
            self.assertEqual(nodata_budget.last_failure_reason, "nodata")
            nodata_analysis = planner._los_analysis(
                [dataset], first, inside, 10, 10
            )
            self.assertIsNone(nodata_analysis["geometric_los"])
            self.assertEqual(nodata_analysis["fresnel_status"], "terrain_unavailable")
            self.assertEqual(nodata_analysis["terrain_failure_reason"], "nodata")
            boundary_budget = planner._TerrainWorkBudget()
            self.assertIsNone(
                _los(
                    [dataset],
                    wgs84(300_025, 200_025),
                    wgs84(301_100, 200_025),
                    10,
                    10,
                    budget=boundary_budget,
                )
            )
            self.assertEqual(boundary_budget.last_failure_reason, "dem_coverage_missing")
        finally:
            dataset.close()
            memory.close()

    def test_sampling_density_uses_actual_resolution_and_raster_direction(self):
        fine_memory, fine = memory_tile(
            300_000,
            np.zeros((100, 100)),
            resolution=50,
            resolution_y=100,
        )
        coarse_memory, coarse = memory_tile(
            300_000, np.zeros((100, 100)), resolution=100
        )
        try:
            first = wgs84(300_025, 200_075)
            east = wgs84(304_975, 200_075)
            north = wgs84(300_025, 195_125)
            east_fractions = planner._los_sampling_fractions(
                [fine], first, east, planner._TerrainWorkBudget()
            )
            coarse_fractions = planner._los_sampling_fractions(
                [coarse], first, east, planner._TerrainWorkBudget()
            )
            north_fractions = planner._los_sampling_fractions(
                [fine], first, north, planner._TerrainWorkBudget()
            )
            self.assertGreater(len(east_fractions), len(coarse_fractions))
            self.assertGreater(len(east_fractions), len(north_fractions))
        finally:
            fine.close()
            coarse.close()
            fine_memory.close()
            coarse_memory.close()

    def test_rotated_affine_grid_controls_path_sampling_direction(self):
        from affine import Affine

        transform = (
            Affine.translation(300_000, 200_100)
            @ Affine.rotation(30)
            @ Affine.scale(50, -100)
        )
        memory, dataset = memory_tile(
            0,
            np.zeros((100, 100)),
            affine_transform=transform,
        )
        try:
            start_xy = transform @ (10, 10)
            end_xy = transform @ (90, 90)
            start = wgs84(*start_xy)
            end = wgs84(*end_xy)
            fractions = planner._los_sampling_fractions(
                [dataset], start, end, planner._TerrainWorkBudget()
            )
            pixels = planner._pixel_coordinates(dataset, start, end, fractions)
            self.assertTrue(fractions)
            for first_pixel, second_pixel in zip(pixels, pixels[1:]):
                self.assertLessEqual(
                    max(
                        abs(second_pixel[0] - first_pixel[0]),
                        abs(second_pixel[1] - first_pixel[1]),
                    ),
                    planner.MAX_PIXEL_STEP + 1e-9,
                )
        finally:
            dataset.close()
            memory.close()

    def test_missing_dem_and_invalid_coordinates_are_unassessed(self):
        missing_budget = planner._TerrainWorkBudget()
        self.assertIsNone(
            _los(
                [],
                (51.5, -1.5),
                (51.51, -1.5),
                10,
                10,
                budget=missing_budget,
            )
        )
        self.assertEqual(missing_budget.last_failure_reason, "dem_missing")
        missing_analysis = planner._los_analysis([], (51.5, -1.5), (51.51, -1.5), 10, 10)
        self.assertIsNone(missing_analysis["geometric_los"])
        self.assertEqual(missing_analysis["fresnel_status"], "terrain_unavailable")
        self.assertEqual(missing_analysis["terrain_failure_reason"], "dem_missing")
        self.assertIsNone(_los([], (91, 0), (0, 0), 10, 10))

    def test_path_sample_cap_fails_closed(self):
        class FineGrid:
            crs = "EPSG:4326"
            transform = from_origin(-1, 1, 0.00001, 0.00001)
            width = 200_000
            height = 200_000

        budget = planner._TerrainWorkBudget()
        with mock.patch(
            "planning.repeater_planner._sample_path_elevations",
            side_effect=AssertionError("over-budget paths must not be sampled"),
        ):
            self.assertIsNone(
                _los([FineGrid()], (0, 0), (0.1, 0), 10, 10, budget=budget)
            )
        self.assertEqual(budget.last_failure_reason, "sample_limit_exhausted")
        analysis_budget = planner._TerrainWorkBudget()
        analysis = planner._los_analysis(
            [FineGrid()],
            (0, 0),
            (0.1, 0),
            10,
            10,
            budget=analysis_budget,
        )
        self.assertIsNone(analysis["geometric_los"])
        self.assertEqual(analysis["fresnel_status"], "unassessed")
        self.assertEqual(analysis["terrain_failure_reason"], "sample_limit_exhausted")

    def test_total_terrain_work_budget_fails_closed(self):
        values = np.zeros((20, 20), dtype="float32")
        memory, dataset = memory_tile(300_000, values)
        try:
            budget = planner._TerrainWorkBudget(maximum=1)
            with mock.patch(
                "planning.repeater_planner._sample_path_elevations",
                side_effect=AssertionError("over-budget paths must not be sampled"),
            ):
                self.assertIsNone(
                    _los(
                        [dataset],
                        wgs84(300_025, 200_075),
                        wgs84(300_975, 200_075),
                        10,
                        10,
                        budget=budget,
                    )
                )
            self.assertEqual(budget.last_failure_status, "unassessed")
            self.assertEqual(budget.last_failure_reason, "work_budget_exhausted")
            analysis_budget = planner._TerrainWorkBudget(maximum=1)
            analysis = planner._los_analysis(
                [dataset],
                wgs84(300_025, 200_075),
                wgs84(300_975, 200_075),
                10,
                10,
                budget=analysis_budget,
            )
            self.assertEqual(analysis["fresnel_status"], "unassessed")
            self.assertEqual(
                analysis["terrain_failure_reason"], "work_budget_exhausted"
            )
        finally:
            dataset.close()
            memory.close()

    def test_extreme_dem_resolution_is_bounded_before_sample_expansion(self):
        class ExtremeGrid:
            crs = "EPSG:4326"
            transform = from_origin(-1, 1, 1e-12, 1e-12)
            width = 2_000_000_000_000
            height = 2_000_000_000_000

        budget = planner._TerrainWorkBudget()
        with mock.patch(
            "planning.repeater_planner._sample_path_elevations",
            side_effect=AssertionError("over-budget paths must not be sampled"),
        ):
            self.assertIsNone(
                _los(
                    [ExtremeGrid()],
                    (0, 0),
                    (0.1, 0),
                    10,
                    10,
                    budget=budget,
                )
            )
        self.assertEqual(budget.last_failure_status, "unassessed")
        self.assertEqual(budget.last_failure_reason, "work_budget_exhausted")

    def test_shared_work_budget_exhausts_across_multiple_los_paths(self):
        memory, dataset = memory_tile(300_000, np.zeros((20, 20)))
        first = wgs84(300_025, 200_075)
        second = wgs84(300_975, 200_075)
        try:
            probe = planner._TerrainWorkBudget()
            self.assertTrue(_los([dataset], first, second, 10, 10, budget=probe))
            path_cost = planner.MAX_TERRAIN_WORK_UNITS - probe.remaining
            shared = planner._TerrainWorkBudget(maximum=path_cost + 1)
            self.assertTrue(_los([dataset], first, second, 10, 10, budget=shared))
            self.assertIsNone(_los([dataset], first, second, 10, 10, budget=shared))
            self.assertEqual(shared.last_failure_reason, "work_budget_exhausted")
        finally:
            dataset.close()
            memory.close()

    def test_deadline_exhaustion_inside_los_sampling_is_unassessed(self):
        class FakeGrid:
            crs = "EPSG:4326"
            transform = from_origin(-1, 1, 0.01, 0.01)
            width = 200
            height = 200

        clock = iter((100, 100, 100, 100, 102))
        budget = planner._TerrainWorkBudget()
        with mock.patch("planning.repeater_planner.time.monotonic", side_effect=lambda: next(clock)), mock.patch(
            "planning.repeater_planner._pixel_coordinates",
            return_value=[(10, 10), (11, 10), (12, 10), (13, 10), (14, 10)],
        ), mock.patch(
            "planning.repeater_planner._sample_path_elevations",
            side_effect=AssertionError("deadline must stop before raster sampling"),
        ):
            result = _los(
                [FakeGrid()],
                (0, 0),
                (0.01, 0),
                10,
                10,
                budget=budget,
                deadline=101,
            )
        self.assertIsNone(result)
        self.assertEqual(budget.last_failure_status, "unassessed")
        self.assertEqual(budget.last_failure_reason, "deadline_exhausted")
        clock = iter((100, 100, 100, 100, 102))
        with mock.patch("planning.repeater_planner.time.monotonic", side_effect=lambda: next(clock)), mock.patch(
            "planning.repeater_planner._pixel_coordinates",
            return_value=[(10, 10), (11, 10), (12, 10), (13, 10), (14, 10)],
        ), mock.patch(
            "planning.repeater_planner._sample_path_elevations",
            side_effect=AssertionError("deadline must stop before raster sampling"),
        ):
            analysis = planner._los_analysis(
                [FakeGrid()],
                (0, 0),
                (0.01, 0),
                10,
                10,
                budget=planner._TerrainWorkBudget(),
                deadline=101,
            )
        self.assertIsNone(analysis["geometric_los"])
        self.assertEqual(analysis["fresnel_status"], "unassessed")
        self.assertEqual(analysis["terrain_failure_reason"], "deadline_exhausted")

    def test_curvature_is_retained_with_resolution_aware_sampling(self):
        memory = MemoryFile()
        dataset = memory.open(
            driver="GTiff",
            width=200,
            height=200,
            count=1,
            dtype="float32",
            crs="EPSG:4326",
            transform=from_origin(-1, 1, 0.01, 0.01),
        )
        dataset.write(np.zeros((200, 200), dtype="float32"), 1)
        try:
            self.assertFalse(_los([dataset], (0, 0), (0.7, 0), 10, 10))
            curved = planner._los_analysis(
                [dataset], (0, 0), (0.7, 0), 10, 10
            )
            self.assertFalse(curved["geometric_los"])
            self.assertEqual(curved["fresnel_status"], "geometric_los_blocked")
            self.assertTrue(_los([dataset], (0, 0), (0.005, 0), 10, 10))
        finally:
            dataset.close()
            memory.close()


if __name__ == "__main__":
    unittest.main()
