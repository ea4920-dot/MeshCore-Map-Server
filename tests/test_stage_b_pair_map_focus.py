from pathlib import Path
import unittest

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


class PairMapFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding='utf-8')

    def test_difference_legend_has_all_four_classes(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("legend")

    def test_difference_layer_does_not_intercept_clicks(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("paths")

    def test_quiet_mode_restores_existing_visibility(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("layers")

    def test_changes_and_reset_clear_comparison_mode(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("clear")


if __name__ == '__main__':
    unittest.main()
