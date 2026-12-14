import unittest
from unittest.mock import patch
import types
import sys
import importlib

class ResolutionTests(unittest.TestCase):
    def setUp(self):
        self.flask = types.ModuleType('flask')
        self.doc = None
        self.flask.request = types.SimpleNamespace(get_json=lambda silent=True: self.doc)
        self.flask.jsonify = lambda *args, **kwargs: (args[0] if args else kwargs) if not kwargs else (kwargs, 400)
        self.patch = patch.dict(sys.modules, {'flask': self.flask})
        self.patch.start()
        sys.modules.pop('planning.area_resolution_endpoint', None)
        self.module = importlib.import_module('planning.area_resolution_endpoint')
        self.routes = {}
        self.app = types.SimpleNamespace(view_functions=self.routes, logger=types.SimpleNamespace(exception=lambda *a: None))
        self.app.post = lambda url: lambda fn: self.routes.setdefault(fn.__name__, fn)
        self.closed = []
        self.calls = []
        class DB:
            def execute(self, *args):
                return types.SimpleNamespace(fetchall=lambda: [])
            def close(inner):
                self.closed.append('db')
        self.DB = DB
        def assess(settings, **kwargs):
            self.calls.append((settings, kwargs))
            return {'status':'available', 'computation_limits':{'status':'not_reached'},
                    'cell_state_counts':{'proposed_local':{'pass':1,'fail':3}},
                    'cell_count':4,'proposed_local_pass_area_m2':9000000,
                    'definite_modelled_additional_local_area_m2':0,
                    'candidate_backhaul':{'state':'unknown'}, 'cells':[{'geometry':'secret'}]}
        self.module.register_stage_b_resolution_endpoint(
            self.app, validate=lambda x: dict(x), assess=assess,
            open_dem=lambda _: ([types.SimpleNamespace(close=lambda: self.closed.append('dem'))], 'available', None),
            dem_directory=lambda: '/dem', connect_readonly=DB,
            budget_factory=lambda maximum: maximum, terrain_units=100,
            deadline_seconds=10, total_paths=50)
        self.endpoint = self.routes['stage_b_resolution_diagnostic']
        self.base = {'cell_size_m':3000, 'max_path_evaluations':100,
                     'proposed_repeater':{'antenna_height_m':8}}
    def tearDown(self):
        self.patch.stop()
        sys.modules.pop('planning.area_resolution_endpoint', None)
    def test_single_resolution_and_bounded_budget(self):
        self.doc = {'assessment':self.base, 'resolution_m':1000}
        result = self.endpoint()
        self.assertEqual(result['resolution_m'],1000)
        self.assertEqual(result['rf_cell_counts']['pass'],1)
        self.assertEqual(self.calls[0][0]['cell_size_m'],1000)
        self.assertEqual(self.calls[0][0]['max_path_evaluations'],50)
        self.assertEqual(self.calls[0][1]['budget'],100)
        self.assertEqual(self.closed,['db','dem'])
        self.assertNotIn('cells',result)
    def test_rejects_invalid_resolutions_without_work(self):
        for value in (0, 500, 1500, True, '1000'):
            self.doc={'assessment':self.base,'resolution_m':value}
            self.assertEqual(self.endpoint()[1],400)
        self.assertEqual(self.calls,[])
    def test_partial_is_not_comparable(self):
        result=self.module.summarize_resolution_result(
            {'status':'partial','computation_limits':{'status':'deadline'},
             'cell_state_counts':{'proposed_local':{'pass':2}}},2000,8)
        self.assertFalse(result['complete'])
        self.assertEqual(result['computation_limit_status'],'deadline')
    def test_missing_payload_rejected(self):
        self.doc={'assessment':self.base}
        self.assertEqual(self.endpoint()[1],400)

if __name__ == '__main__': unittest.main()
