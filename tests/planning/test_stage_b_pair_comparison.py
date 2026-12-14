import unittest
from planning.area_pair_comparison import compare_candidate_assessments


def assessment(states, *, limit='not_reached', status='available', baseline='fail'):
    return {'status': status, 'computation_limits': {'status': limit},
            'candidate_backhaul': {'state': 'unknown'},
            'cells': [{'cell_id': str(i), 'area_m2': 100., 'existing_state': baseline,
                       'proposed_local_state': state} for i, state in enumerate(states)]}


class PairComparisonTests(unittest.TestCase):
    def test_explored_local_advantage(self):
        result = compare_candidate_assessments(assessment(['pass','fail','fail']), assessment(['pass','pass','fail']))
        self.assertEqual(result['status'], 'comparable')
        self.assertEqual(result['winner'], 'explored')
        self.assertEqual(result['areas']['explored_only_m2'], 100.)
        self.assertEqual(result['areas']['both_pass_m2'], 100.)

    def test_unknown_not_failure(self):
        result = compare_candidate_assessments(assessment(['unknown']), assessment(['pass']))
        self.assertEqual(result['areas']['unresolved_m2'], 100.)
        self.assertEqual(result['winner'], 'tie')

    def test_incomplete_not_ranked(self):
        result = compare_candidate_assessments(assessment(['pass'], limit='work_budget_exhausted', status='partial'), assessment(['pass']))
        self.assertEqual(result['status'], 'incomplete')
        self.assertIsNone(result['winner'])

    def test_grid_mismatch(self):
        result = compare_candidate_assessments(assessment(['pass']), assessment(['pass','fail']))
        self.assertEqual(result['status'], 'incomparable_grid')

    def test_baseline_mismatch(self):
        result = compare_candidate_assessments(assessment(['pass']), assessment(['pass'], baseline='unknown'))
        self.assertEqual(result['status'], 'incomparable_baseline')

    def test_duplicate_cell_rejected(self):
        original = assessment(['pass','fail'])
        original['cells'][1]['cell_id'] = '0'
        with self.assertRaises(ValueError):
            compare_candidate_assessments(original, assessment(['pass','fail']))


if __name__ == '__main__':
    unittest.main()
