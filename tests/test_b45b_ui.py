from pathlib import Path

def test_fine_verification_is_separate_and_uses_same_assessment():
    html=(Path(__file__).resolve().parents[1]/'templates'/'index.html').read_text()
    assert "Verify at 1 km" in html
    assert "stageBLastAssessment=JSON.parse(JSON.stringify(assessment))" in html
    assert "settings.proposed_repeater.coordinates=[site.lat,site.lon]" in html
    assert "resolution_m:1000" in html
    assert "result.complete" in html
    assert "Preliminary ranking unchanged" in html
    assert "Do not compare coverage areas or re-rank" in html
    assert "snapshot!==stageBExploreVersion" in html
