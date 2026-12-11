from frontend_contract_source import combined_source
from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_template_renders():
    Environment().from_string(combined_source()).render()

def test_controls_are_inside_map_and_unique():
    s = combined_source()
    start = s.index('<div id="plannerMapPanel">')
    end = s.index('<aside id="plannerSidebar"')
    fragment = s[start:end]
    for name in ('plannerToolbar','plannerLayers','mapLegend','drawArea','clearArea','planButton','showExistingRepeaters','showConnectionPaths','showSiteCoverage'):
        assert s.count(f'id="{name}"') == 1
        assert f'id="{name}"' in fragment
    assert 'id="mapLegend" open' not in s

def test_rf_backhaul_and_rank_handlers_preserved():
    s = combined_source()
    for token in ("fetch('/api/lab/plan/c3'", "fetch('/api/lab/c3/backhaul'", "fetch('/api/lab/coverage-assessment'", 'c3-ranked-pin', 'selectSite(site)', 'drawExistingRepeaters()', 'Math.min(first.lat,e.latlng.lat)'):
        assert token in s
