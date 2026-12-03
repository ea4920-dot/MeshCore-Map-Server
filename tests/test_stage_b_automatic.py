
from pathlib import Path
import unittest

HTML = Path(__file__).parents[1] / 'templates' / 'index.html'


class AutomaticWardrivingTests(unittest.TestCase):

    def test_opt_out_and_automatic_default(self):
        text = HTML.read_text()

        self.assertIn(
            'id="stageBAutomatic" type="checkbox" checked',
            text,
        )
        self.assertIn(
            "if($('stageBAutomatic').checked&&currentCandidates.length)",
            text,
        )
        self.assertIn(
            'stageBExploreButton.click();',
            text,
        )

    def test_conditional_scenario_and_missing_evidence(self):
        text = HTML.read_text()

        self.assertIn(
            "if(!candidates.length){assessment.active_repeater_ids=null;",
            text,
        )
        self.assertIn("assessment.active_repeater_ids=ids;", text)
        self.assertIn("available.has(item.public_key)", text)
        self.assertIn("Their activity is not verified.", text)
        self.assertIn("?await automaticStageBScenario(assessment)", text)

    def test_missing_receiver_height_not_invented(self):
        text = HTML.read_text()

        self.assertIn(
            "if(!$('coverageReceiverHeight').value.trim())",
            text,
        )
        self.assertIn("Automatic assessment waiting:", text)


if __name__ == '__main__':
    unittest.main()
