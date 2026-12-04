from pathlib import Path
HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_internal_comparisons_hidden_but_retained():
    html = HTML.read_text()
    for id in ('stageCManualExplore','stageBPairPanel','coverageComparisonPanel','wholeAreaPanel','stageBRun'):
        assert f'id="{id}"' in html
    assert '#labView .c28-internal-only{display:none!important}' in html
    assert "tools.classList.add('c28-internal-only')" in html
    assert 'id="stageBPairPanel" class="stage-b-panel c28-internal-only"' in html

def test_public_planning_still_requests_fine_mode():
    html = HTML.read_text()
    assert "verification_mode:'fine_1km'" in html
    assert 'id="quickPlanButton"' in html
    assert 'id="stageBAutomatic"' in html
    assert 'id="stageCUnifiedResults"' in html
    assert 'id="stageCShowPreliminary"' in html
