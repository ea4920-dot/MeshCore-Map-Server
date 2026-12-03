from pathlib import Path
import unittest

TEMPLATE=Path(__file__).resolve().parents[1]/'templates'/'index.html'

class StageBWebsiteTests(unittest.TestCase):
    def test_optional_panel_and_status(self):
        s=TEMPLATE.read_text()
        for token in ('id="stageBRecommendations"','id="stageBRun"','id="stageBStatus"','id="stageBResults"'):
            self.assertIn(token,s)
    def test_existing_api_and_ui_preserved(self):
        s=TEMPLATE.read_text()
        for token in ("fetch('/api/lab/plan'", "fetch('/api/lab/stage-b/assess-shortlist'",'id="candidateList"','id="coverageSettingsPanel"'):
            self.assertIn(token,s)
    def test_no_automatic_expensive_request(self):
        s=TEMPLATE.read_text()
        self.assertIn("stageBButton.addEventListener('click'",s)
        self.assertIn('currentCandidates.slice(0,5)',s)
        self.assertIn('coverageAssessmentSettings(boundary)',s)
        self.assertIn('selectCandidate(legacy.rank)',s)
