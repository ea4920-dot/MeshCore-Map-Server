import unittest
from planning.area_search import geographic_exploration

REQUEST = {'area': {'south': 51.45, 'west': -1.9, 'north': 51.6, 'east': -1.7}, 'grid_size': 9, 'max_radius_km': 8}

class SearchTests(unittest.TestCase):
    def test_bounded_and_deterministic(self):
        targets = [{'lat':51.51,'lon':-1.78,'weight':1}]
        repeaters = [{'lat':51.52,'lon':-1.8}]
        first = geographic_exploration(REQUEST, targets, repeaters)
        self.assertEqual(first, geographic_exploration(REQUEST, targets, repeaters))
        self.assertEqual(len(first['shortlist']), 5)
        self.assertEqual(first['grid_points_evaluated'], 81)
        self.assertTrue(all(not s['radio_assessed'] for s in first['shortlist']))
    def test_unknown_backhaul_is_not_pass(self):
        result = geographic_exploration(REQUEST, [], [])
        self.assertTrue(all(not s['directory_backhaul_within_radius'] for s in result['shortlist']))
        self.assertEqual(result['status'], 'insufficient_survey_evidence')
    def test_limits(self):
        with self.assertRaises(ValueError):
            geographic_exploration(REQUEST, [], [], limit=6)
        with self.assertRaises(ValueError):
            geographic_exploration(REQUEST, [{'lat':91,'lon':0,'weight':1}], [])
        with self.assertRaises(ValueError):
            geographic_exploration(REQUEST, [], [], min_separation_km=0)
    def test_diversity(self):
        from planning.location_lab import distance_km
        result = geographic_exploration(REQUEST, [], [], min_separation_km=3)
        sites = result['shortlist']
        for i, a in enumerate(sites):
            for b in sites[i+1:]:
                self.assertGreaterEqual(distance_km(a['lat'],a['lon'],b['lat'],b['lon']), 3 - 1e-6)

if __name__ == '__main__': unittest.main()
