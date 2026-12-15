"""Static contract for the mobile-first Tactical Cartographic Workbench."""
from pathlib import Path
from html.parser import HTMLParser
from jinja2 import Environment

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "index.html"


class _Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = {}
        self.layers = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if "id" in props:
            assert props["id"] not in self.ids, f"duplicate HTML ID {props['id']}"
            self.ids[props["id"]] = tag
        if "data-layer" in props:
            self.layers.append(props["data-layer"])


def test_tactical_template_renders_and_keeps_core_controls():
    html = TEMPLATE.read_text(encoding="utf-8")
    Environment().parse(html)
    parser = _Elements()
    parser.feed(html)
    for key in (
        "map", "labMap", "mapView", "labView", "plannerSidebar", "plannerLayout",
        "session", "mapTab", "labTab", "overlap", "d2HeardLayer", "d2Open",
        "d3ConfidenceControls", "plannerToolbar", "plannerMetrics", "planButton",
    ):
        assert key in parser.ids
    assert parser.layers == []  # heatmap/both removed; dots only


def test_mobile_control_grid_and_single_viewport_are_explicit():
    root = TEMPLATE.parents[1]
    html = TEMPLATE.read_text(encoding="utf-8")
    css = (root / "static/css/tactical-workbench.css").read_text(encoding="utf-8")
    planner_js = (root / "static/js/repeater-planner.js").read_text(encoding="utf-8")

    assert "/static/css/tactical-workbench.css" in html
    assert 'class="toolbar reception-layer-toolbar"' in html
    assert "grid-template-columns: repeat(6, minmax(0, 1fr))" in css
    assert "button[data-layer] { grid-column: span 2" in css
    assert "grid-template-rows: minmax(0, 55fr) minmax(0, 45fr)" in css
    assert "#mapView, #plannerLayout { grid-template-columns" in css
    assert "height: 100dvh" in css
    assert "window.meshcorePlannerMap = labMap" in planner_js
    assert "labMap.invalidateSize()" in planner_js
    assert "display: contents" not in css
    assert "backdrop-filter: blur" in css
