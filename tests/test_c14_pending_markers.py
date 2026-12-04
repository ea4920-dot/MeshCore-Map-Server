from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_preliminary_markers_hidden_during_auto_planning():
    text = HTML.read_text(encoding='utf-8')
    assert "if($('stageBAutomatic').checked&&currentCandidates.length){" in text
    assert "labMap.removeLayer(layers.candidates);" in text
    assert "labMap.removeLayer(layers.visibility);" in text
    assert "$('candidatePanel').hidden=true;" in text

def test_request_invalidation_and_fallback():
    text = HTML.read_text(encoding='utf-8')
    assert '++stageBExploreVersion;\n   clearPlan();' in text
    assert "Preliminary locations remain available." in text
    assert "No completed 1 km recommendations." in text
    assert "stageCRecommendationMarkers.set(rank,marker)" in text
