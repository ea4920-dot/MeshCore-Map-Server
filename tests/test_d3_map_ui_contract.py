"""Protect the D3 map UI from accidental Jinja and Leaflet scope errors."""

from frontend_contract_source import combined_source
from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_template_renders_and_d3_controls_are_reception_only():
    html = combined_source()
    Environment().parse(html)
    assert html.count('id="d3ConfidenceControls"') == 1
    assert html.count('id="d3ConfidenceMessage"') == 1
    assert html.index('id="d3ConfidenceControls"') < html.index('id="labView"')
    assert "'/api/d3/coverage-confidence'" in html
    assert 'const d3ConfidenceLayer=L.layerGroup().addTo(map)' in html
    assert "map.removeLayer(d3ConfidenceLayer)" in html
    assert "'hypothetical'" not in html  # never present as a fake verified status
    assert "$('d3Assess').onclick" in html
    assert 'Missing receptions are unknown' in html
