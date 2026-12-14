import math
import unittest

from rf.coverage_gain import aggregate_coverage_gain
from rf.coverage_grid import (
    MAX_CELL_SIZE_M,
    MAX_GRID_CELLS,
    generate_coverage_grid,
)


class CoverageGridTests(unittest.TestCase):
    BBOX = {"west": -0.01, "south": -0.01, "east": 0.01, "north": 0.01}
    L_SHAPE = [
        (0.0, 0.0),
        (0.02, 0.0),
        (0.02, 0.01),
        (0.01, 0.01),
        (0.01, 0.02),
        (0.0, 0.02),
    ]

    def test_rectangular_boundary_clips_cells_and_conserves_spherical_area(self):
        result = generate_coverage_grid(self.BBOX, 500)
        expected_area = (
            6_371_007.1809**2
            * math.radians(self.BBOX["east"] - self.BBOX["west"])
            * (
                math.sin(math.radians(self.BBOX["north"]))
                - math.sin(math.radians(self.BBOX["south"]))
            )
        )

        self.assertEqual(result["boundary_type"], "bounding_box")
        self.assertGreater(result["cell_count"], 1)
        self.assertTrue(any(cell["clipped"] for cell in result["cells"]))
        self.assertTrue(
            all(
                cell["area_m2"] <= result["cell_size_m"] ** 2 + 1e-6
                for cell in result["cells"]
            )
        )
        self.assertTrue(
            all(
                self.BBOX["west"] - 1e-8 <= cell["sample_point"]["lon"]
                <= self.BBOX["east"] + 1e-8
                and self.BBOX["south"] - 1e-8 <= cell["sample_point"]["lat"]
                <= self.BBOX["north"] + 1e-8
                for cell in result["cells"]
            )
        )
        self.assertAlmostEqual(
            result["boundary_area_m2"], expected_area, delta=expected_area * 1e-8
        )
        self.assertLessEqual(
            abs(result["area_conservation_error_m2"]),
            result["area_conservation_tolerance_m2"],
        )
        self.assertAlmostEqual(
            math.fsum(cell["sample_weight_m2"] for cell in result["cells"]),
            result["grid_area_m2"],
            places=8,
        )

    def test_irregular_polygon_clipping_and_samples_stay_in_polygon(self):
        result = generate_coverage_grid(self.L_SHAPE, 400)
        self.assertEqual(result["boundary_type"], "polygon")
        self.assertGreater(result["cell_count"], 1)
        for cell in result["cells"]:
            lon = cell["sample_point"]["lon"]
            lat = cell["sample_point"]["lat"]
            self.assertTrue(self._point_in_polygon((lon, lat), self.L_SHAPE))
            self.assertEqual(cell["sample_weight_m2"], cell["area_m2"])

    def test_long_polygon_edges_are_densified_before_projection(self):
        polygon = [
            (0.0, 0.0),
            (1.0, 0.0),
            (1.0, 0.5),
            (0.5, 0.5),
            (0.5, 1.0),
            (0.0, 1.0),
        ]
        result = generate_coverage_grid(polygon, 20_000)
        self.assertEqual(result["boundary_type"], "polygon")
        self.assertGreater(result["cell_count"], 10)
        self.assertLessEqual(
            abs(result["area_conservation_error_m2"]),
            result["area_conservation_tolerance_m2"],
        )

    def test_different_cell_sizes_cover_the_same_domain(self):
        fine = generate_coverage_grid(self.BBOX, 250)
        coarse = generate_coverage_grid(self.BBOX, 750)
        self.assertNotEqual(fine["cell_count"], coarse["cell_count"])
        self.assertEqual(fine["boundary_area_m2"], coarse["boundary_area_m2"])
        self.assertAlmostEqual(fine["grid_area_m2"], coarse["grid_area_m2"], places=6)

    def test_cell_identifiers_are_stable_and_compatible_with_coverage_gain(self):
        first = generate_coverage_grid(self.BBOX, 500)
        second = generate_coverage_grid(dict(reversed(list(self.BBOX.items()))), 500)
        self.assertEqual(first["cells"], second["cells"])
        self.assertEqual(
            [cell["cell_id"] for cell in first["cells"]],
            sorted(cell["cell_id"] for cell in first["cells"]),
        )

        gain_cells = [
            {
                **cell,
                "existing_state": "fail",
                "proposed_state": "pass",
            }
            for cell in first["cells"]
        ]
        gain = aggregate_coverage_gain(gain_cells)
        self.assertAlmostEqual(gain["additional_area_m2"], first["grid_area_m2"])

    def test_polygon_vertex_order_does_not_change_results(self):
        rotated = self.L_SHAPE[2:] + self.L_SHAPE[:2]
        reversed_ring = list(reversed(self.L_SHAPE))
        expected = generate_coverage_grid(self.L_SHAPE, 400)

        self.assertEqual(expected, generate_coverage_grid(rotated, 400))
        self.assertEqual(expected, generate_coverage_grid(reversed_ring, 400))
        self.assertEqual(
            expected,
            generate_coverage_grid(
                {"type": "Polygon", "coordinates": [self.L_SHAPE + [self.L_SHAPE[0]]]},
                400,
            ),
        )

    def test_rejects_empty_malformed_and_self_intersecting_boundaries(self):
        invalid_boundaries = [
            [],
            [(0, 0), (1, 0)],
            [(0, 0), (1, 1), (2, 2)],
            [(0, 0), (1, 1), (0, 1), (1, 0)],
            [(0, 0), (1, 0), (0, 0)],
            [(0, 0), (1, math.nan), (0, 1)],
            {"west": 0, "south": 0, "east": 0, "north": 1},
            {"west": 0, "south": 1, "east": 1, "north": 0},
            {
                "type": "Polygon",
                "coordinates": [[(0, 0), (1, 0), (0, 1)], [(0.1, 0.1)]],
            },
        ]
        for boundary in invalid_boundaries:
            with self.subTest(boundary=boundary):
                with self.assertRaises((TypeError, ValueError)):
                    generate_coverage_grid(boundary, 100)

    def test_rejects_antimeridian_crossing_and_high_latitude_boundaries(self):
        with self.assertRaisesRegex(ValueError, "antimeridian"):
            generate_coverage_grid(
                {"west": 170, "south": 10, "east": -170, "north": 20}, 10_000
            )
        with self.assertRaisesRegex(ValueError, "antimeridian"):
            generate_coverage_grid(
                [(179, 10), (-179, 10), (-179, 11), (179, 11)], 10_000
            )
        with self.assertRaisesRegex(ValueError, "latitudes"):
            generate_coverage_grid(
                {"west": 0, "south": 79, "east": 1, "north": 81}, 10_000
            )
        with self.assertRaisesRegex(ValueError, "projection radius"):
            generate_coverage_grid(
                {"west": -80, "south": -20, "east": 80, "north": 20},
                100_000,
            )

    def test_enforces_cell_count_and_projection_work_limits(self):
        with self.assertRaisesRegex(ValueError, "1-cell limit"):
            generate_coverage_grid(self.BBOX, 500, max_cells=1)
        with self.assertRaisesRegex(ValueError, "max_cells"):
            generate_coverage_grid(self.BBOX, 500, max_cells=MAX_GRID_CELLS + 1)
        with self.assertRaisesRegex(ValueError, "candidate-cell work limit"):
            generate_coverage_grid(self.BBOX, 1)
        with self.assertRaisesRegex(ValueError, "cell_size_m"):
            generate_coverage_grid(self.BBOX, 0)
        with self.assertRaisesRegex(ValueError, "cell_size_m"):
            generate_coverage_grid(self.BBOX, MAX_CELL_SIZE_M + 1)

    def test_dem_resolution_is_checked_and_partial_edge_cells_are_flagged(self):
        result = generate_coverage_grid(
            self.BBOX, 100, dem_resolution_m=30
        )
        self.assertTrue(result["dem_resolution_compatible"])
        self.assertEqual(result["dem_resolution_m"], 30)
        self.assertTrue(any(cell["below_dem_resolution"] for cell in result["cells"]))
        self.assertTrue(
            all(cell["below_dem_resolution"] is not None for cell in result["cells"])
        )

        without_dem = generate_coverage_grid(self.BBOX, 100)
        self.assertIsNone(without_dem["dem_resolution_m"])
        self.assertTrue(
            all(cell["below_dem_resolution"] is None for cell in without_dem["cells"])
        )
        with self.assertRaisesRegex(ValueError, "at least the supplied DEM resolution"):
            generate_coverage_grid(self.BBOX, 20, dem_resolution_m=30)
        with self.assertRaisesRegex(ValueError, "dem_resolution_m"):
            generate_coverage_grid(self.BBOX, 100, dem_resolution_m=0)

    @staticmethod
    def _point_in_polygon(point, polygon):
        x, y = point
        inside = False
        for index, (x0, y0) in enumerate(polygon):
            x1, y1 = polygon[(index + 1) % len(polygon)]
            cross = (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)
            if (
                abs(cross) <= 1e-9
                and min(x0, x1) - 1e-9 <= x <= max(x0, x1) + 1e-9
                and min(y0, y1) - 1e-9 <= y <= max(y0, y1) + 1e-9
            ):
                return True
            if (y0 > y) != (y1 > y):
                crossing_x = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                if x < crossing_x:
                    inside = not inside
        return inside


if __name__ == "__main__":
    unittest.main()
