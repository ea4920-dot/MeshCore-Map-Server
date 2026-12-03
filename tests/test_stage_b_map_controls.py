from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_map_toolbar_has_compare_engines_control():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert 'id="quickExploreLocations"' in html
    assert html.index('id="quickPlanButton"') < html.index('id="quickExploreLocations"')
    assert 'id="quickExploreLocations"' in html
    assert 'id="quickExploreHint"' in html
    assert 'Pink original; cyan explored; grey incomplete' in html


def test_comparison_delegates_to_existing_action():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert "const stageBExploreSource=$('stageBExplore');" in html
    assert 'stageBExploreSource.click();' in html
    assert 'quickExploreLocations.disabled=stageBExploreSource.disabled;' in html
    assert "$('stageBRecommendations').open=true;" in html


def test_existing_workflows_preserved():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert 'id="quickPlanButton"' in html
    assert 'id="stageBExplore"' in html
    assert "fetch('/api/lab/stage-b/explore'" in html
    assert 'id="stageBExploreMarkers"' in html
