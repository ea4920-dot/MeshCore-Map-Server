import unittest
from html.parser import HTMLParser
from pathlib import Path


TEMPLATE = Path(__file__).parents[1] / "templates" / "index.html"


class PlannerLegendParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.legend_depth = 0
        self.summary_depth = 0
        self.summary = []
        self.entries = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "details" and attrs.get("id") == "mapLegend":
            self.legend_depth = 1
            self.assert_collapsed_by_default = "open" not in attrs
        elif self.legend_depth and tag == "details":
            self.legend_depth += 1
        if self.legend_depth:
            if tag == "summary":
                self.summary_depth += 1
            elif tag == "span" and self.summary_depth == 0:
                self.entries.append("")

    def handle_endtag(self, tag):
        if tag == "summary" and self.summary_depth:
            self.summary_depth -= 1
        if tag == "details" and self.legend_depth:
            self.legend_depth -= 1

    def handle_data(self, data):
        if self.legend_depth and self.summary_depth:
            self.summary.append(data.strip())
        elif self.legend_depth and self.entries:
            self.entries[-1] += data.strip()


class MapLegendTests(unittest.TestCase):
    def test_planner_legend_expands_collapses_and_remembers_preference(self):
        template = TEMPLATE.read_text(encoding="utf-8")
        parser = PlannerLegendParser()
        parser.feed(template)
        legend_markup = template.split('<details id="mapLegend"', 1)[1].split(
            "</details>", 1
        )[0]

        self.assertTrue(parser.assert_collapsed_by_default)
        self.assertEqual("".join(parser.summary), "Key")
        self.assertEqual(
            parser.entries,
            [
                "Existing repeater",
                "Received packet",
                "Survey route",
                "Weak / uncertain area",
                "Candidate site",
                "Terrain clear",
                "Terrain blocked",
                "Unassessed · no line if DEM unavailable",
                "Modelled local pass (not confirmed)",
                "Modelled overlap",
                "Unknown / unresolved",
                "Screened fail (hidden by default)",
                "Unassessed area",
            ],
        )
        for color in ("#8b7bff", "#44b9e8", "#70d6a5", "#ff6f61", "#ff617f"):
            self.assertIn(color, legend_markup)
        for color in ("#47d18c", "#ff625f", "#b9c4cb"):
            self.assertIn(color, template)
        for terrain_class in ("clear", "blocked", "unassessed"):
            self.assertIn(f'class="legend-line {terrain_class}"', legend_markup)
        self.assertIn("addEventListener('toggle'", template)
        self.assertIn("localStorage.getItem('plannerMapLegendExpanded')", template)
        self.assertIn("localStorage.setItem('plannerMapLegendExpanded'", template)
        self.assertIn("String(mapLegend.open)", template)
        self.assertIn("disableClickPropagation(mapLegend)", template)
        self.assertIn("disableScrollPropagation(mapLegend)", template)


if __name__ == "__main__":
    unittest.main()
