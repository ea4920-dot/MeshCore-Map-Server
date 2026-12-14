import unittest
from copy import deepcopy
from planning.area_assessment_runner import assess_and_rank_shortlist


def result(states, backhaul='pass', complete=True):
    return {
        'status': 'available' if complete else 'partial',
        'computation_limits': {'status': 'not_reached' if complete else 'deadline'},
        'candidate_backhaul': {'state': backhaul},
        'cells': [
            {'cell_id': f'cell-{i}', 'area_m2': 100.0,
             'existing_state': existing, 'proposed_local_state': proposed}
            for i, (existing, proposed) in enumerate(states)
        ],
    }


class StageBAssessmentRunnerTests(unittest.TestCase):
    def setUp(self):
        self.sites = [
            {'candidate_id': 'a', 'coordinates': [51.5, -1.7], 'antenna_height_m': 5, 'legacy_score': 91},
            {'candidate_id': 'b', 'coordinates': [51.6, -1.8], 'antenna_height_m': 10, 'legacy_score': 84},
        ]

    def test_assesses_both_with_shared_context_and_preserves_legacy(self):
        calls = []
        shared = {'existing_state_cache': {}}
        def assess(request, **kwargs):
            calls.append((deepcopy(request), kwargs['existing_state_cache']))
            return result([('fail', 'pass'), ('unknown', 'pass')]) if request['proposed_repeater']['antenna_height_m'] == 5 else result([('fail', 'fail'), ('unknown', 'pass')])
        output = assess_and_rank_shortlist({'boundary': 'validated'}, self.sites, assess, shared_kwargs=shared, count=2)
        self.assertEqual(output['ranking']['ranked'][0]['id'], 'a')
        self.assertEqual(output['ranking']['ranked'][0]['legacy_score'], 91)
        self.assertEqual(output['ranking']['ranked'][0]['additional_local_area_m2'], 100)
        self.assertEqual(output['ranking']['ranked'][0]['candidate_pass_over_unknown_area_m2'], 100)
        self.assertIs(calls[0][1], calls[1][1])
        self.assertEqual(calls[0][0]['proposed_repeater']['coordinates'], (51.5, -1.7))

    def test_partial_assessment_excluded_not_treated_as_failure(self):
        def assess(request):
            return result([('fail', 'pass')], complete=request['proposed_repeater']['antenna_height_m'] == 5)
        output = assess_and_rank_shortlist({}, self.sites, assess)
        self.assertEqual(output['ranking']['assessed_candidate_count'], 1)
        self.assertEqual(output['ranking']['excluded'][0]['candidate_id'], 'b')

    def test_unknown_backhaul_never_verified(self):
        output = assess_and_rank_shortlist({}, self.sites[:1], lambda req: result([('fail', 'pass')], backhaul='unknown'))
        self.assertIsNone(output['ranking']['ranked'][0]['conditional_network_gain_area_m2'])
        self.assertFalse(output['ranking']['ranked'][0]['network_gain_is_verified'])

    def test_invalid_shortlist_rejected_before_work(self):
        calls = []
        for sites in ([], self.sites * 3, [self.sites[0], self.sites[0]],
                      [{'candidate_id': 'bad', 'coordinates': [float('nan'), 0], 'antenna_height_m': 5}]):
            with self.assertRaises(ValueError):
                assess_and_rank_shortlist({}, sites, lambda req: calls.append(req))
        self.assertFalse(calls)

    def test_path_limit_forwarded_and_source_settings_unchanged(self):
        settings = {'boundary': {'south': 1}, 'max_path_evaluations': 500}
        captured = []
        def assess(request):
            captured.append(request)
            return result([('fail', 'pass')])
        assess_and_rank_shortlist(settings, self.sites[:1], assess, per_candidate_path_limit=100)
        self.assertEqual(captured[0]['max_path_evaluations'], 100)
        self.assertEqual(settings['max_path_evaluations'], 500)
        self.assertNotIn('proposed_repeater', settings)

    def test_assessment_errors_propagate(self):
        def assess(request):
            raise RuntimeError('terrain budget exhausted')
        with self.assertRaisesRegex(RuntimeError, 'terrain budget exhausted'):
            assess_and_rank_shortlist({}, self.sites[:1], assess)


if __name__ == '__main__':
    unittest.main()
