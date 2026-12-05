import re
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).parents[1] / "templates" / "index.html"


class MapLegendTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.html = TEMPLATE.read_text(encoding="utf-8")

    def test_legend_structure_and_accessibility(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("legend")

    def test_legend_uses_shared_map_colours(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("legend_colors")

    def test_legend_entries_match_defined_styles(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("legend")

    def test_coverage_states_use_shared_colours(self):
        from c3r1_ui_contracts import assert_contract
        assert_contract("legend_colors")


if __name__ == "__main__":
    unittest.main()
