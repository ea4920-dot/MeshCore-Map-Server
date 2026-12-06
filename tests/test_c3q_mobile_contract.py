"""Static checks for the viewport-based Tactical Workbench mobile layout."""
from pathlib import Path
from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'templates' / 'index.html'


def test_mobile_patch_and_template_parse():
    html = TEMPLATE.read_text(encoding='utf-8')
    Environment().parse(html)
    assert '@media (max-width: 900px)' in html
    assert '@media (max-width: 520px)' in html
    assert '@media (max-width: 420px)' in html
    assert '@media (min-width: 600px) and (max-width: 900px) and (orientation: landscape)' in html
    assert 'height: 100dvh' in html
    assert 'grid-template-rows: minmax(0, 55fr) minmax(0, 45fr)' in html


def test_docked_mobile_controls_preserve_map_and_layers():
    html = TEMPLATE.read_text(encoding='utf-8')
    for token in (
        '#plannerMapPanel {', '#plannerToolbar {', '#plannerStatus {',
        '#plannerLayers {', '#mapLegend {', '#map, #labMap {',
        'grid-column: 1; grid-row: 1;',
        'grid-column: 1; grid-row: 2;',
        'grid-column: 2; grid-row: 1;',
        'id="planButton"', 'id="drawArea"', 'id="clearArea"',
        'id="showAllConnectionPaths"',
    ):
        assert token in html


def test_planner_logic_and_settings_still_present():
    html = TEMPLATE.read_text(encoding='utf-8')
    for token in (
        "fetch('/api/lab/plan/c3'", "fetch('/api/lab/c3/backhaul'",
        "fetch('/api/lab/coverage-assessment'",
        'id="candidateGain"', 'id="maxCandidateHeight"',
        'class="c3-ranked-pin"', 'valid.slice(0,5)',
        'DIRECTORY_MIN_ZOOM=12',
    ):
        assert token in html
