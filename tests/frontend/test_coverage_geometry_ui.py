import unittest
from pathlib import Path
from rf.coverage_grid import generate_coverage_grid

ROOT = Path(__file__).resolve().parents[2]


class CoverageGeometryUITests(unittest.TestCase):
    def test_clipped_grid_geometry_is_opt_in_and_closed(self):
        boundary = {'south': 51.372121, 'west': -2.261810,
                    'north': 51.407480, 'east': -2.236340}
        plain = generate_coverage_grid(boundary, 1000)
        mapped = generate_coverage_grid(boundary, 1000, include_geometry=True)
        self.assertEqual(len(plain['cells']), len(mapped['cells']))
        self.assertTrue(all('geometry' not in cell for cell in plain['cells']))
        for cell in mapped['cells']:
            self.assertEqual(cell['geometry']['type'], 'MultiPolygon')
            self.assertTrue(cell['geometry']['coordinates'])
            for polygon in cell['geometry']['coordinates']:
                self.assertEqual(polygon[0][0], polygon[0][-1])
                self.assertGreaterEqual(len(polygon[0]), 4)
                self.assertTrue(all(-180 <= lon <= 180 and -90 <= lat <= 90
                                    for lon, lat in polygon[0]))

    def test_ui_has_polygon_overlay_and_hidden_settings(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("local_coverage")


if __name__ == '__main__':
    unittest.main()
