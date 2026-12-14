"""Contract tests: exploration feeds real existing runner, no RF maths duplicated."""
import unittest
from unittest.mock import patch

from planning.area_search_assessment import assess_explored_locations


class B3SearchAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.request = {'max_radius_km': 15}
        self.targets = [{'lat': 51.5, 'lon': -1.7, 'weight': 1}]
        self.repeaters = [{'lat': 51.51, 'lon': -1.69}]
        self.settings = {'active_repeater_ids': None, 'max_path_evaluations': 100}
        self.pool = {'status': 'geographic_preselection_only', 'grid_points_evaluated': 2,
                     'shortlist': [{'id': 'explore-1', 'lat': 51.5, 'lon': -1.7},
                                   {'id': 'explore-2', 'lat': 51.51, 'lon': -1.71}]}

    def invoke(self, assess, **kw):
        return assess_explored_locations(self.request, self.targets, self.repeaters,
                                         self.settings, assess, antenna_height_m=5,
                                         radio_profile={'tx_power_dbm': 22}, **kw)

    @patch('planning.area_search_assessment.geographic_exploration')
    def test_new_sites_sent_to_existing_runner_with_separate_requests(self, explore):
        explore.return_value = self.pool
        calls = []
        def assess(request, **kwargs):
            calls.append(request)
            return {'status': 'partial', 'computation_limits': {'status': 'deadline_reached'}, 'cells': []}
        result = self.invoke(assess, count=2, per_candidate_path_limit=40)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]['proposed_repeater']['coordinates'], (51.5, -1.7))
        self.assertEqual(calls[1]['proposed_repeater']['coordinates'], (51.51, -1.71))
        self.assertEqual([r['max_path_evaluations'] for r in calls], [40, 40])
        self.assertEqual(self.settings['max_path_evaluations'], 100)
        self.assertIsNone(calls[0]['active_repeater_ids'])
        self.assertEqual(result['ranking']['assessed_candidate_count'], 0)
        self.assertEqual(len(result['ranking']['excluded']), 2)
        self.assertEqual(result['assessments'][0]['computation_limit_status'], 'deadline_reached')
        self.assertNotIn('comparison', result)

    @patch('planning.area_search_assessment.geographic_exploration')
    def test_empty_shortlist_does_not_call_assessment(self, explore):
        explore.return_value = {**self.pool, 'shortlist': []}
        def forbidden(*args, **kwargs):
            self.fail('assessment must not run')
        result = self.invoke(forbidden)
        self.assertEqual(result['status'], 'no_explored_sites')

    @patch('planning.area_search_assessment.geographic_exploration')
    def test_shared_resources_forwarded(self, explore):
        explore.return_value = {**self.pool, 'shortlist': self.pool['shortlist'][:1]}
        marker = object()
        def assess(request, **kwargs):
            self.assertIs(kwargs['budget'], marker)
            return {'status': 'partial', 'computation_limits': {'status': 'work_budget_reached'}, 'cells': []}
        result = self.invoke(assess, shared_kwargs={'budget': marker})
        self.assertEqual(result['assessments'][0]['computation_limit_status'], 'work_budget_reached')

    def test_invalid_height_rejected(self):
        with self.assertRaises(ValueError):
            assess_explored_locations(self.request, self.targets, self.repeaters,
                                      self.settings, lambda *_: {}, antenna_height_m=float('nan'))

    @patch('planning.area_search_assessment.geographic_exploration')
    def test_missing_terrain_does_not_become_coverage_success(self, explore):
        explore.return_value = {**self.pool, 'shortlist': self.pool['shortlist'][:1]}
        result = self.invoke(lambda request, **kw: {
            'status': 'available', 'computation_limits': {'status': 'not_reached'},
            'cells': [], 'candidate_backhaul': {'state': 'unknown'},
        })
        self.assertEqual(result['ranking']['assessed_candidate_count'], 0)
        self.assertEqual(len(result['ranking']['excluded']), 1)


if __name__ == '__main__':
    unittest.main()
