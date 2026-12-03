import unittest
from pathlib import Path
from stage_b_pair_comparison import compare_candidate_assessments

G = {'type': 'MultiPolygon', 'coordinates': [[[[ -1.8,51.5],[-1.7,51.5],[-1.7,51.6],[-1.8,51.5]]]]}

def result(state, geometry=G):
    return {'status':'available','computation_limits':{'status':'not_reached'},
            'candidate_backhaul':{'state':'unknown'},'cells':[{'cell_id':'a','area_m2':100,
            'existing_state':'unknown','proposed_local_state':state,'geometry':geometry}]}

class OverlayTests(unittest.TestCase):
    def test_clipped_geometry_preserved(self):
        r=compare_candidate_assessments(result('pass'),result('fail'))
        self.assertEqual(r['cells'][0]['geometry'],G)
        self.assertEqual(r['cells'][0]['classification'],'original_only')
    def test_mismatched_geometry_rejected(self):
        other={'type':'MultiPolygon','coordinates':[[[[-1.9,51.5],[-1.7,51.5],[-1.7,51.6],[-1.9,51.5]]]]}
        with self.assertRaises(ValueError):compare_candidate_assessments(result('pass'),result('pass',other))
    def test_no_geometry_legacy_compatibility(self):
        a=result('pass',None);b=result('fail',None)
        self.assertNotIn('geometry',compare_candidate_assessments(a,b)['cells'][0])
    def test_invalid_geometry_rejected(self):
        bad={'type':'MultiPolygon','coordinates':[[[[float('nan'),51.5],[-1.7,51.5],[-1.7,51.6],[-1.8,51.5]]]]}
        with self.assertRaises(ValueError):compare_candidate_assessments(result('pass',bad),result('fail',bad))
    def test_ui_controls_and_noninteractive_layer(self):
        text=(Path(__file__).resolve().parents[1]/'templates'/'index.html').read_text(encoding='utf-8')
        for value in ('stageBPairShowDifference','stageBPairDifferencePane','interactive:false','stageBPairDrawDifference'):
            self.assertIn(value,text)

if __name__=='__main__':unittest.main()
