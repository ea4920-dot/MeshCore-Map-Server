"""Stage B2 HTTP contract tests; all terrain/RF computations are mocked.

The real numerical engine is covered by its existing regression suite.
"""
import unittest
from unittest.mock import patch

import app as server


class StageBShortlistAPITests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        self.document = {
            'assessment': {
                'proposed_repeater': {
                    'coordinates': [51.5, -1.7],
                    'antenna_height_m': 5,
                    'radio_profile': None,
                }
            },
            'candidates': [
                {'rank': 1, 'lat': 51.5, 'lon': -1.7, 'score': 90.0},
                {'rank': 2, 'lat': 51.6, 'lon': -1.8, 'score': 80.0},
            ],
        }

    def post(self, data):
        return self.client.post('/api/lab/stage-b/assess-shortlist', json=data)

    def test_rejects_malformed_request_without_assessment(self):
        for value in ([], {}, {'candidates': [], 'assessment': {}},
                      {'candidates': [None], 'assessment': {}}):
            with self.subTest(value=value):
                response = self.post(value)
                self.assertEqual(response.status_code, 400)

    def test_rejects_invalid_candidates_without_assessment(self):
        import copy
        invalid = [
            {'rank': 1, 'lat': 91, 'lon': -1.7, 'score': 90},
            {'rank': 1, 'lat': 51.5, 'lon': -1.7, 'score': float('inf')},
            {'rank': True, 'lat': 51.5, 'lon': -1.7, 'score': 90},
        ]
        for bad in invalid:
            with self.subTest(candidate=bad):
                doc = copy.deepcopy(self.document)
                doc['candidates'] = [bad]
                self.assertEqual(self.post(doc).status_code, 400)
        doc = copy.deepcopy(self.document)
        doc['candidates'].append(doc['candidates'][0])
        self.assertEqual(self.post(doc).status_code, 400)

    def test_shortlist_limit_rejected(self):
        doc = dict(self.document)
        doc['candidates'] = [
            {'rank': i + 1, 'lat': 51.5, 'lon': -1.7, 'score': 80}
            for i in range(6)
        ]
        self.assertEqual(self.post(doc).status_code, 400)

    def test_success_preserves_legacy_scores_and_hides_cell_data(self):
        settings = {
            'active_repeater_ids': None,
            'max_path_evaluations': 100,
            'proposed_repeater': self.document['assessment']['proposed_repeater'],
        }
        class FakeBudget:
            pass
        with patch.object(server, 'validate_coverage_assessment_request', return_value=settings), \
             patch.object(server, '_open_dem', return_value=([], 'available', None)), \
             patch.object(server, 'create_terrain_work_budget', return_value=FakeBudget()), \
             patch('planning.area_assessment_runner.assess_and_rank_shortlist') as runner:
            runner.return_value = {
                'result_type': 'stage_b_experimental_assessed_shortlist',
                'comparison': {'candidates': [{'assessment': {'cells': [{'secret': 'internal'}]}}]},
                'ranking': {'ranked': [{'id': 'planner-rank-1', 'legacy_score': 90.0}]},
            }
            response = self.post(self.document)
            self.assertEqual(response.status_code, 200, response.get_json())
            result = response.get_json()
            self.assertNotIn('comparison', result)
            self.assertEqual(result['ranking']['ranked'][0]['legacy_score'], 90.0)
            args, kwargs = runner.call_args
            self.assertEqual([s['legacy_score'] for s in args[1]], [90.0, 80.0])
            self.assertIsNone(kwargs['shared_kwargs']['directory_rows'])
            self.assertEqual(kwargs['count'], 2)
            self.assertLessEqual(kwargs['per_candidate_path_limit'], 100)

    def test_invalid_assessment_settings_return_400(self):
        with patch.object(server, 'validate_coverage_assessment_request', side_effect=ValueError('invalid radio profile')):
            response = self.post(self.document)
        self.assertEqual(response.status_code, 400)


if __name__ == '__main__':
    unittest.main()
