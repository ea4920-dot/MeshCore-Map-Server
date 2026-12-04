from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_one_primary_results_panel():
 text=HTML.read_text()
 assert 'id="stageCUnifiedResults"' in text
 assert 'id="stageCAdvancedResults"' in text
 assert 'id="stageCShowPreliminary"' in text
 assert "const ranked=output.ranking?.ranked||[];" in text
 assert "legacyPanel.hidden=!toggleC.classList.contains('active')" in text
def test_uncertainty_and_fallback():
 text=HTML.read_text()
 assert 'Conditional model estimate' in text
 assert 'No complete RF-informed recommendations' in text
 assert "$('candidatePanel').hidden=false" in text
 assert 'stageBExploreLayer' in text
