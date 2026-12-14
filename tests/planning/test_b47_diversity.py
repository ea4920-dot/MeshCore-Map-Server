import unittest

from planning.area_site_selection import select_evidence_aware_sites


class DiversityTests(unittest.TestCase):

    def test_overlapping_coverage(self):
        cells = [
            {'id': 'a', 'area_m2': 100, 'existing_state': 'unknown'},
            {'id': 'b', 'area_m2': 200, 'existing_state': 'unknown'},
            {'id': 'c', 'area_m2': 300, 'existing_state': 'unknown'},
        ]

        candidates = [
            {
                'id': 'first',
                'cell_states': {'a': 'pass', 'b': 'pass'},
            },
            {
                'id': 'second',
                'cell_states': {'b': 'pass', 'c': 'pass'},
            },
        ]

        result = select_evidence_aware_sites(candidates, cells)
        ranked = result['ranked']

        # Second ranks first by its larger individual coverage.
        self.assertEqual(ranked[0]['id'], 'second')
        self.assertEqual(
            ranked[0]['distinct_from_higher_ranked_area_m2'], 500
        )

        self.assertEqual(ranked[1]['id'], 'first')
        self.assertEqual(
            ranked[1]['shared_with_higher_ranked_area_m2'], 200
        )
        self.assertEqual(
            ranked[1]['distinct_from_higher_ranked_area_m2'], 100
        )

    def test_weighted_distinct_coverage(self):
        cells = [
            {
                'id': 'weak',
                'area_m2': 100,
                'existing_state': 'unknown',
                'priority_weight': 2,
            },
            {
                'id': 'ordinary',
                'area_m2': 100,
                'existing_state': 'unknown',
                'priority_weight': 1,
            },
        ]

        candidates = [
            {
                'id': 'a',
                'cell_states': {'weak': 'pass'},
            },
            {
                'id': 'b',
                'cell_states': {'ordinary': 'pass'},
            },
        ]

        ranked = select_evidence_aware_sites(candidates, cells)['ranked']

        self.assertEqual(ranked[0]['id'], 'a')
        self.assertEqual(ranked[0]['weighted_distinct_area_m2'], 200)
        self.assertEqual(ranked[1]['weighted_distinct_area_m2'], 100)

    def test_unknown_cells_are_not_coverage(self):
        cells = [
            {'id': 'x', 'area_m2': 100, 'existing_state': 'unknown'}
        ]

        candidates = [
            {'id': 'a', 'cell_states': {'x': 'unknown'}},
            {'id': 'b', 'cell_states': {'x': 'unassessed'}},
        ]

        ranked = select_evidence_aware_sites(candidates, cells)['ranked']

        for site in ranked:
            self.assertEqual(
                site['distinct_from_higher_ranked_area_m2'], 0
            )
            self.assertEqual(
                site['shared_with_higher_ranked_area_m2'], 0
            )
            self.assertFalse(site['diversity_is_network_gain'])

    def test_existing_ranking_is_preserved(self):
        cells = [
            {'id': 'x', 'area_m2': 100, 'existing_state': 'fail'},
            {'id': 'y', 'area_m2': 200, 'existing_state': 'unknown'},
        ]

        candidates = [
            {'id': 'a', 'cell_states': {'x': 'pass'}},
            {'id': 'b', 'cell_states': {'y': 'pass'}},
        ]

        ranked = select_evidence_aware_sites(candidates, cells)['ranked']

        self.assertEqual([site['id'] for site in ranked], ['a', 'b'])


if __name__ == '__main__':
    unittest.main()
