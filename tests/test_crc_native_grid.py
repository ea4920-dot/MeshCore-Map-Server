import os
import unittest
from unittest.mock import patch
from coverage_grid import generate_assessment_grid, generate_coverage_grid
from crc_engine_config import exact_regular_grid

class NativeGridTests(unittest.TestCase):
    bounds = dict(west=-2, east=-1.8, south=51.4, north=51.6)
    env = dict(RF_CRC_ENGINE='full', RF_CRC_NATIVE_AREA='1', RF_CRC_NATIVE_GRID='1')

    def test_regular_weighted_grid(self):
        with patch.dict(os.environ, self.env):
            grid = generate_assessment_grid(self.bounds, 2000, include_geometry=True)
        cells = grid['cells']
        self.assertIsNotNone(exact_regular_grid([(c['sample_point']['lat'], c['sample_point']['lon']) for c in cells]))
        self.assertAlmostEqual(sum(c['area_m2'] for c in cells)/grid['boundary_area_m2'], 1)
        self.assertGreater(cells[0]['area_m2'], cells[-1]['area_m2'])
        self.assertEqual(cells[0]['geometry']['type'], 'MultiPolygon')

    def test_legacy_and_polygon(self):
        with patch.dict(os.environ, self.env | {'RF_CRC_ENGINE':'legacy'}):
            self.assertEqual(generate_assessment_grid(self.bounds, 2000), generate_coverage_grid(self.bounds, 2000))
        polygon = [(-2,51.4),(-1.8,51.4),(-1.9,51.6)]
        with patch.dict(os.environ, self.env):
            self.assertEqual(generate_assessment_grid(polygon, 2000), generate_coverage_grid(polygon, 2000))
            with self.assertRaises(ValueError):
                generate_assessment_grid(self.bounds, 100, max_cells=10)

    def test_grid_independent_of_area(self):
        with patch.dict(os.environ, self.env | {'RF_CRC_NATIVE_AREA':'0'}):
            grid = generate_assessment_grid(self.bounds, 2000)
        self.assertIsNotNone(exact_regular_grid([(c['sample_point']['lat'], c['sample_point']['lon']) for c in grid['cells']]))

    def test_stress_policy_opt_in(self):
        from stage_c3_planner_policy import planner_work_limits, public_planner_budget
        for mode, flag, expected in [('legacy','1',(120000,2000000)), ('full','0',(120000,2000000)), ('full','1',(600000,10000000))]:
            with patch.dict(os.environ, {'RF_CRC_ENGINE':mode,'RF_CRC_NATIVE_STRESS':flag}):
                self.assertEqual(planner_work_limits(), expected)
                self.assertEqual(public_planner_budget()['total_work_units'], expected[1])
