"""Endpoint contract tests with isolated Flask/DB/terrain dependencies."""
import importlib.util
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path

MODULE = Path(__file__).parents[2] / 'planning/area_search_endpoint.py'


class FakeApp:
    def __init__(self):
        self.view_functions = {}
        self.logger = types.SimpleNamespace(exception=lambda *a: None)

    def post(self, route):
        def decorator(fn):
            self.view_functions[fn.__name__] = fn
            self.route = route
            return fn
        return decorator


class FakeDB:
    def __init__(self):
        self.closed = False

    def execute(self, sql, params=()):
        return types.SimpleNamespace(fetchall=lambda: [])

    def close(self):
        self.closed = True


class StageB3EndpointTests(unittest.TestCase):
    def setUp(self):
        flask = types.ModuleType('flask')
        self.request = types.SimpleNamespace(document={})
        flask.request = types.SimpleNamespace(get_json=lambda silent=True: self.request.document)
        flask.jsonify = lambda *args, **kwargs: kwargs if kwargs else args[0]
        planner = types.ModuleType('planning.repeater_planner')
        planner.MAX_PLANNING_ROWS = 100
        planner.PlanningLimitError = type('PlanningLimitError', (ValueError,), {})
        planner.validate_plan_request = lambda x: x
        planner.collect_planning_evidence = lambda rows, directory, area: {
            'targets': [], 'survey': {'packet_reception_count': 0,
                                      'weak_reception_cells': 0, 'surveyed_uncertain_cells': 0}}
        planner._valid_directory_positions = lambda directory, area, radius: []
        assessment = types.ModuleType('planning.area_search_assessment')
        self.calls = []
        def assess(*args, **kwargs):
            self.calls.append((args, kwargs))
            return {'status': 'no_complete_assessments', 'ranking': {'ranked': []},
                    'exploration': {'shortlist': []}, 'assessments': [], 'note': 'Conditional.'}
        assessment.assess_explored_locations = assess
        self.patcher = patch.dict(sys.modules, {'flask': flask, 'planning.repeater_planner': planner,
                                                 'planning.area_search_assessment': assessment})
        self.patcher.start()
        spec = importlib.util.spec_from_file_location('stage_b_search_endpoint_test', MODULE)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.app = FakeApp()
        self.db = FakeDB()
        self.datasets = [types.SimpleNamespace(close=lambda: None)]
        self.budgets = []
        self.module.register_stage_b_search(
            self.app, connect_readonly=lambda: self.db,
            validate_coverage_assessment_request=lambda x: x,
            run_coverage_assessment=lambda *args, **kwargs: {},
            open_dem=lambda _: (self.datasets, 'available', None),
            dem_directory=lambda: '/dem',
            create_terrain_work_budget=lambda maximum: self.budgets.append(maximum) or maximum,
            terrain_work_units=800000, time_limit_seconds=10, max_total_paths=10000)
        self.endpoint = self.app.view_functions['stage_b_explore']
        self.planning = {'area': {'south': 1, 'north': 2, 'west': 3, 'east': 4},
                         'recommendation_count': 5, 'max_radius_km': 15}
        self.assessment = {'boundary': dict(self.planning['area']),
                           'proposed_repeater': {'antenna_height_m': 5, 'radio_profile': None},
                           'max_path_evaluations': 10000}

    def tearDown(self):
        self.patcher.stop()

    def test_route_and_bounded_fair_limits(self):
        self.request.document = {'planning': self.planning, 'assessment': self.assessment}
        result = self.endpoint()
        self.assertEqual(self.app.route, '/api/lab/stage-b/explore')
        self.assertEqual(result['limits']['per_candidate_path_limit'], 2000)
        self.assertEqual(result['limits']['per_candidate_terrain_work_units'], 160000)
        self.assertEqual(result['survey']['packet_reception_count'], 0)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn('comparison', result)

    def test_mismatched_boundary_rejected(self):
        self.request.document = {'planning': self.planning,
                                 'assessment': {**self.assessment, 'boundary': {'south': 0}}}
        response, status = self.endpoint()
        self.assertEqual(status, 400)
        self.assertIn('boundary', response['detail'])

    def test_extra_input_rejected(self):
        self.request.document = {'planning': self.planning, 'assessment': self.assessment, 'rows': []}
        response, status = self.endpoint()
        self.assertEqual(status, 400)

    def test_no_implicit_active_repeaters(self):
        self.request.document = {'planning': self.planning,
                                 'assessment': {**self.assessment, 'active_repeater_ids': None}}
        self.endpoint()
        args, kwargs = self.calls[0]
        self.assertIsNone(args[3]['active_repeater_ids'])

    def test_duplicate_registration_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'already registered'):
            self.module.register_stage_b_search(
                self.app,
                connect_readonly=lambda: self.db,
                validate_coverage_assessment_request=lambda x: x,
                run_coverage_assessment=lambda *a, **kw: {},
                open_dem=lambda _: ([], 'available', None),
                dem_directory=lambda: '/dem',
                create_terrain_work_budget=lambda maximum: maximum,
                terrain_work_units=800000,
                time_limit_seconds=10,
                max_total_paths=10000,
            )


if __name__ == '__main__':
    unittest.main()
