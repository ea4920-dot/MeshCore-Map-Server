from pathlib import Path

HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'

def test_one_primary_map_action():
    text=HTML.read_text()
    assert 'id="quickPlanButton"' in text
    assert 'id="quickExploreLocations"' not in text
    assert 'id="stageCManualExplore"' in text
    assert 'id="stageBExplore"' in text

def test_progress_and_failure_fallback():
    text=HTML.read_text()
    for phrase in ('Finding candidate locations', 'Checking RF coverage at 1 km',
                   'Ranking completed RF assessments', 'Preliminary locations remain available'):
        assert phrase in text
    assert "stageCResetMap();" in text
    assert "$('candidatePanel').hidden=false;" in text

def test_map_sync_preserved():
    text=HTML.read_text()
    assert 'stageCRecommendationMarkers.set(rank,marker)' in text
    assert 'stageCSelectRecommendation(rank)' in text
