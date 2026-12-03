import unittest
from pathlib import Path
from stage_b_coverage_adapter import rank_assessed_candidates

ROOT = Path(__file__).resolve().parents[1]

class StageBScenarioAuditTests(unittest.TestCase):
    def test_incomplete_candidate_has_reason_fields(self):
        result = rank_assessed_candidates({'candidates': [{
            'candidate_id': 'planner-rank-1',
            'assessment': {'status': 'partial', 'computation_limits': {'status': 'path_limit_reached'}, 'cells': []},
        }]})
        self.assertEqual(result['excluded'][0]['computation_limit_status'], 'path_limit_reached')
        self.assertEqual(result['excluded'][0]['cell_count'], 0)

    def test_ui_uses_submitted_scenario(self):
        source = (ROOT / 'templates/index.html').read_text(encoding='utf-8')
        self.assertIn('stageBScenarioUsed=scenarioForRequest;', source)
        self.assertIn('Network scenario used for this assessment', source)
        self.assertIn('scanCapped', source)
        self.assertIn('item.computation_limit_status', source)

if __name__ == '__main__':
    unittest.main()
