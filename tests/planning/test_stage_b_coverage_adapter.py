import unittest
from copy import deepcopy
from planning.area_coverage_adapter import rank_assessed_candidates


def entry(name, states, backhaul='pass', complete=True):
    cells = [{'cell_id': f'cell-{i}', 'area_m2': 100.0,
              'existing_state': existing, 'proposed_local_state': proposed}
             for i, (existing, proposed) in enumerate(states)]
    return {'candidate_id': name, 'coordinates': [51.5, -1.7], 'assessment': {
        'status': 'available' if complete else 'partial',
        'computation_limits': {'status': 'not_reached' if complete else 'deadline'},
        'candidate_backhaul': {'state': backhaul}, 'cells': cells}}


class CoverageAdapterTests(unittest.TestCase):
    def test_definite_gain_not_unknown(self):
        a = entry('a', [('fail', 'pass'), ('unknown', 'pass')])
        b = entry('b', [('fail', 'fail'), ('unknown', 'pass')])
        result = rank_assessed_candidates({'candidates': [b, a]}, {'a': 82}, 2)
        self.assertEqual(result['ranked'][0]['id'], 'a')
        self.assertEqual(result['ranked'][0]['additional_local_area_m2'], 100)
        self.assertEqual(result['ranked'][0]['candidate_pass_over_unknown_area_m2'], 100)
        self.assertEqual(result['ranked'][0]['legacy_score'], 82)

    def test_unknown_backhaul_not_verified(self):
        a = entry('a', [('fail', 'pass')], backhaul='unknown')
        result = rank_assessed_candidates({'candidates': [a]})['ranked'][0]
        self.assertIsNone(result['conditional_network_gain_area_m2'])
        self.assertFalse(result['network_gain_is_verified'])

    def test_partial_excluded(self):
        a = entry('a', [('fail', 'pass')], complete=False)
        result = rank_assessed_candidates({'candidates': [a]})
        self.assertEqual(result['status'], 'no_complete_assessments')
        self.assertEqual(len(result['excluded']), 1)

    def test_mismatched_baselines_rejected(self):
        a = entry('a', [('fail', 'pass')])
        b = entry('b', [('unknown', 'pass')])
        with self.assertRaisesRegex(ValueError, 'baseline'):
            rank_assessed_candidates({'candidates': [a, b]})

    def test_mismatched_grids_rejected(self):
        a = entry('a', [('fail', 'pass')])
        b = deepcopy(a)
        b['candidate_id'] = 'b'
        b['assessment']['cells'][0]['cell_id'] = 'other'
        with self.assertRaisesRegex(ValueError, 'grids'):
            rank_assessed_candidates({'candidates': [a, b]})

    def test_completed_and_partial_mixed(self):
        a = entry('a', [('fail', 'pass')])
        b = entry('b', [('fail', 'pass')], complete=False)
        result = rank_assessed_candidates({'candidates': [a, b]})
        self.assertEqual(result['assessed_candidate_count'], 1)
        self.assertEqual(len(result['excluded']), 1)


if __name__ == '__main__':
    unittest.main()
