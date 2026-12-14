import unittest
from planning.area_site_selection import select_evidence_aware_sites


class StageBTests(unittest.TestCase):
    def setUp(self):
        self.cells = [
            {'id': 'weak', 'area_m2': 100, 'existing_state': 'fail', 'priority_weight': 2},
            {'id': 'unknown', 'area_m2': 50, 'existing_state': 'unknown'},
            {'id': 'served', 'area_m2': 40, 'existing_state': 'pass'},
        ]

    def test_definite_gain_not_confused_with_unknown_or_overlap(self):
        result = select_evidence_aware_sites([{'id': 'a', 'backhaul_state': 'screened_clear',
            'cell_states': {'weak': 'pass', 'unknown': 'pass', 'served': 'pass'}}], self.cells)
        site = result['ranked'][0]
        self.assertEqual(site['additional_local_area_m2'], 100)
        self.assertEqual(site['weighted_weak_area_gain_m2'], 200)
        self.assertEqual(site['candidate_pass_over_unknown_area_m2'], 50)
        self.assertEqual(site['existing_overlap_area_m2'], 40)
        self.assertFalse(site['network_gain_is_verified'])

    def test_backhaul_unknown_never_claims_connected_gain(self):
        site = select_evidence_aware_sites([{'id': 'a', 'cell_states': {'weak': 'pass'}}], self.cells)['ranked'][0]
        self.assertIsNone(site['conditional_network_gain_area_m2'])

    def test_screened_backhaul_priority_and_deterministic_ties(self):
        sites = [
            {'id': 'z', 'backhaul_state': 'unknown', 'cell_states': {'weak': 'pass'}},
            {'id': 'b', 'backhaul_state': 'screened_clear', 'cell_states': {'weak': 'pass'}},
            {'id': 'a', 'backhaul_state': 'screened_clear', 'cell_states': {'weak': 'pass'}},
        ]
        self.assertEqual([s['id'] for s in select_evidence_aware_sites(sites, self.cells)['ranked']], ['a', 'b', 'z'])

    def test_unknown_never_promoted_to_failure(self):
        cells = [{'id': 'x', 'area_m2': 10, 'existing_state': 'unassessed'}]
        site = select_evidence_aware_sites([{'id': 'a', 'cell_states': {'x': 'pass'}}], cells)['ranked'][0]
        self.assertEqual(site['additional_local_area_m2'], 0)
        self.assertEqual(site['candidate_pass_over_unknown_area_m2'], 10)

    def test_invalid_and_unbounded_inputs(self):
        with self.assertRaises(ValueError):
            select_evidence_aware_sites([], self.cells, count=6)
        with self.assertRaises(ValueError):
            select_evidence_aware_sites([{'id': 'a', 'cell_states': {'missing': 'pass'}}], self.cells)
        with self.assertRaises(ValueError):
            select_evidence_aware_sites([], [{'id': 'x', 'area_m2': float('nan'), 'existing_state': 'fail'}])

    def test_coverage_gain_outranks_unverified_backhaul(self):
        cells = [
            {'id': 'weak', 'area_m2': 100, 'existing_state': 'fail'},
            {'id': 'extra', 'area_m2': 500, 'existing_state': 'fail'},
        ]
        sites = [
            {
                'id': 'small',
                'backhaul_state': 'screened_clear',
                'cell_states': {'weak': 'pass'},
            },
            {
                'id': 'large',
                'backhaul_state': 'unknown',
                'cell_states': {'weak': 'pass', 'extra': 'pass'},
            },
        ]

        ranked = select_evidence_aware_sites(sites, cells)['ranked']

        self.assertEqual([site['id'] for site in ranked], ['large', 'small'])
        self.assertIsNone(ranked[0]['conditional_network_gain_area_m2'])
        self.assertFalse(ranked[0]['network_gain_is_verified'])


    def test_local_coverage_breaks_zero_gain_tie(self):
        cells = [
            {'id': 'a', 'area_m2': 100, 'existing_state': 'unknown'},
            {'id': 'b', 'area_m2': 300, 'existing_state': 'unknown'},
        ]
        sites = [
            {
                'id': 'small',
                'backhaul_state': 'screened_clear',
                'cell_states': {'a': 'pass'},
            },
            {
                'id': 'large',
                'backhaul_state': 'unknown',
                'cell_states': {'a': 'pass', 'b': 'pass'},
            },
        ]

        ranked = select_evidence_aware_sites(sites, cells)['ranked']

        self.assertEqual([s['id'] for s in ranked], ['large', 'small'])
        self.assertEqual(ranked[0]['additional_local_area_m2'], 0)
        self.assertEqual(ranked[0]['local_pass_area_m2'], 400)
        self.assertEqual(ranked[0]['weighted_local_pass_area_m2'], 400)
        self.assertEqual(
            ranked[0]['candidate_pass_over_unknown_area_m2'], 400
        )
        self.assertFalse(ranked[0]['network_gain_is_verified'])

    def test_definite_gain_remains_primary(self):
        cells = [
            {'id': 'definite', 'area_m2': 100, 'existing_state': 'fail'},
            {'id': 'unknown', 'area_m2': 1000, 'existing_state': 'unknown'},
        ]
        sites = [
            {
                'id': 'definite_gain',
                'cell_states': {'definite': 'pass'},
            },
            {
                'id': 'large_local',
                'cell_states': {'unknown': 'pass'},
            },
        ]

        ranked = select_evidence_aware_sites(sites, cells)['ranked']

        self.assertEqual(ranked[0]['id'], 'definite_gain')
        self.assertEqual(ranked[0]['additional_local_area_m2'], 100)
        self.assertEqual(ranked[1]['additional_local_area_m2'], 0)
        self.assertEqual(ranked[1]['local_pass_area_m2'], 1000)

    def test_wardriving_weight_changes_local_ranking(self):
        cells = [
            {
                'id': 'weak',
                'area_m2': 100,
                'existing_state': 'unknown',
                'priority_weight': 2,
            },
            {
                'id': 'ordinary',
                'area_m2': 150,
                'existing_state': 'unknown',
                'priority_weight': 1,
            },
        ]
        sites = [
            {
                'id': 'ordinary_site',
                'cell_states': {'ordinary': 'pass'},
            },
            {
                'id': 'weak_site',
                'cell_states': {'weak': 'pass'},
            },
        ]

        ranked = select_evidence_aware_sites(sites, cells)['ranked']

        self.assertEqual(ranked[0]['id'], 'weak_site')
        self.assertEqual(ranked[0]['local_pass_area_m2'], 100)
        self.assertEqual(ranked[0]['weighted_local_pass_area_m2'], 200)
        self.assertEqual(ranked[1]['local_pass_area_m2'], 150)
        self.assertEqual(ranked[1]['weighted_local_pass_area_m2'], 150)


if __name__ == '__main__':
    unittest.main()
