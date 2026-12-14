from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_site_assessment_layer_controls_and_screening_contract():
    html = (ROOT / 'templates/index.html').read_text()
    js = (ROOT / 'static/js/repeater-planner.js').read_text()
    for name in ('manualSiteWide', 'manualSiteNear', 'manualSiteDetail', 'manualSiteLinks', 'manualSiteUnknown'):
        assert html.count(f'id="{name}"') == 1
        assert name in js
    assert 'surrounding area not assessed' in js
    assert 'linksLayer.clearLayers()' in js
    assert 'renderCoverage(lastResult)' in js
