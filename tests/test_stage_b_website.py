from pathlib import Path
import unittest

TEMPLATE=Path(__file__).resolve().parents[1]/'templates'/'index.html'

class StageBWebsiteTests(unittest.TestCase):
    def test_optional_panel_and_status(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("layers")
    def test_existing_api_and_ui_preserved(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("single_planner")
    def test_no_automatic_expensive_request(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("no_auto")
