from pathlib import Path

HTML = Path(__file__).parents[1] / 'templates' / 'index.html'

def test_exploration_is_opt_in_and_does_not_replace_legacy_plan():
    text = HTML.read_text()
    assert 'id="stageBExplore"' in text
    assert "fetch('/api/lab/stage-b/explore'" in text
    assert "fetch('/api/lab/plan'" in text
    assert 'stageBPlanningRequest=body;' in text
    assert 'resetStageBExploration();' in text

def test_map_markers_and_incomplete_diagnostics():
    text = HTML.read_text()
    assert 'stageBExploreLayer=L.layerGroup()' in text
    assert 'stageBExploreMarkers' in text
    assert "output.ranking?.excluded||[]" in text
    assert 'not a confirmed failure' in text
    assert 'not verified' in text
