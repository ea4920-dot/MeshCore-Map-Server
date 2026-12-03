import re
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).parents[1] / "templates" / "index.html"


class MapLegendTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.html = TEMPLATE.read_text(encoding="utf-8")

    def test_legend_structure_and_accessibility(self):
        html = self.html
        self.assertRegex(
            html,
            r'<details id="mapLegend"[^>]*aria-label="Map legend"'
        )
        self.assertIn("<summary>Key</summary>", html)
        self.assertIn('id="plannerLegendRows"', html)
        self.assertIn(
            "localStorage.getItem('plannerMapLegendExpanded')",
            html
        )
        self.assertIn(
            "localStorage.setItem('plannerMapLegendExpanded'",
            html
        )
        self.assertIn("addEventListener('toggle'", html)
        self.assertIn("disableClickPropagation(mapLegend)", html)
        self.assertIn("disableScrollPropagation(mapLegend)", html)

    def test_legend_uses_shared_map_colours(self):
        html = self.html

        self.assertIn("const PLANNER_STYLE=Object.freeze({", html)
        self.assertIn("const legendEntries=[", html)
        self.assertIn(
            "symbol.style.setProperty('--symbol-colour',PLANNER_STYLE[key])",
            html
        )

        expected = {
            "existing": "#2563eb",
            "candidate": "#ec4899",
            "alternative": "#00c9dd",
            "packet": "#38bdf8",
            "weak": "#f97316",
            "uncertain": "#facc15",
            "route": "#14b8a6",
            "clear": "#14b8a6",
            "blocked": "#ef4444",
            "unassessed": "#94a3b8",
            "pass": "#16c784",
            "overlap": "#8b5cf6",
            "unknown": "#eab308",
            "fail": "#64748b",
            "visibility": "#8fe3ff",
        }

        style_block = html.split(
            "const PLANNER_STYLE=Object.freeze({", 1
        )[1].split("});", 1)[0]

        for name, colour in expected.items():
            self.assertRegex(
                style_block,
                rf"\b{name}:'{re.escape(colour)}'"
            )

    def test_legend_entries_match_defined_styles(self):
        html = self.html

        entries_block = html.split(
            "const legendEntries=[", 1
        )[1].split("];", 1)[0]

        entries = re.findall(
            r"\['(diamond|circle|line|square)','(\w+)','([^']+)'\]",
            entries_block
        )

        self.assertEqual(len(entries), 15)

        keys = [key for _, key, _ in entries]

        self.assertEqual(len(keys), len(set(keys)))

        for required in (
            "existing", "candidate", "alternative",
            "packet", "weak", "uncertain", "route",
            "visibility", "clear", "blocked",
            "unassessed", "pass", "overlap",
            "unknown", "fail"
        ):
            self.assertIn(required, keys)

        self.assertTrue(
            any("Unknown / unresolved" in label
                for _, _, label in entries)
        )

    def test_coverage_states_use_shared_colours(self):
        html = self.html

        self.assertIn("PLANNER_STYLE.pass", html)
        self.assertIn("PLANNER_STYLE.overlap", html)
        self.assertIn("PLANNER_STYLE.unknown", html)
        self.assertIn("PLANNER_STYLE.unassessed", html)
        self.assertIn("PLANNER_STYLE.fail", html)


if __name__ == "__main__":
    unittest.main()
