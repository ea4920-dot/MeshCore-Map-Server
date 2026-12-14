import unittest
from planning.area_pair_endpoint import compare_pair


class PairEndpointTests(unittest.TestCase):
    def test_rejects_missing_or_mismatched_settings(self):
        def validate(doc):
            return dict(doc, max_path_evaluations=100)
        deps = dict(validate=validate, assess=lambda *a, **kw: None,
                    open_dem=lambda _: ([], None, None), dem_directory=lambda: None,
                    connect_readonly=lambda: None, budget_factory=lambda **kw: None,
                    terrain_units=100, deadline_seconds=10, total_paths=100)
        with self.assertRaises(ValueError):
            compare_pair({}, **deps)
        with self.assertRaises(ValueError):
            compare_pair({'assessment': {'proposed_repeater': {}}, 'original': {}, 'explored': {}}, **deps)

    def test_two_sites_share_assumptions_and_have_independent_budgets(self):
        calls = []
        class Connection:
            def execute(self, *args):
                class Result:
                    def fetchall(self): return []
                return Result()
            def close(self): pass
        class Dataset:
            def close(self): calls.append('closed')
        def validate(doc): return dict(doc, max_path_evaluations=80)
        def assess(doc, **kw):
            calls.append((doc['proposed_repeater']['coordinates'], doc['max_path_evaluations'], kw['budget']))
            return {'status':'partial','computation_limits':{'status':'work_budget_exhausted'},'cells':[]}
        result = compare_pair({'assessment':{'cell_size_m':3000},
                               'original':{'coordinates':[51,-1]},
                               'explored':{'coordinates':[52,-2]}},
            validate=validate, assess=assess, open_dem=lambda _: ([Dataset()], None, None),
            dem_directory=lambda: None, connect_readonly=Connection,
            budget_factory=lambda maximum: maximum, terrain_units=200,
            deadline_seconds=10, total_paths=100)
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual([x[1:] for x in calls[:2]], [(50,100),(50,100)])
        self.assertIn('closed', calls)
