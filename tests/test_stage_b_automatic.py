
from pathlib import Path
import unittest

HTML = Path(__file__).parents[1] / 'templates' / 'index.html'


class AutomaticWardrivingTests(unittest.TestCase):

    def test_opt_out_and_automatic_default(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("no_auto")

    def test_conditional_scenario_and_missing_evidence(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("uncertainty")

    def test_missing_receiver_height_not_invented(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("radio")


if __name__ == '__main__':
    unittest.main()
