from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_main_results_and_survey_disclosure():
 text=HTML.read_text()
 assert '<summary>Recommended locations</summary>' in text
 assert 'No usable wardriving evidence for this area.' in text
 assert 'weightingC?.matched_target_count' in text
 assert 'stageCUnifiedResults' in text

def test_legacy_tools_grouped_and_map_legend():
 text=HTML.read_text()
 assert "tools.id='stageCLegacyTools'" in text
 assert 'tools.append(coverage,wholeArea)' in text
 assert 'advanced.append(pair)' in text
 assert 'selected planning area (not coverage)' in text
 assert 'modelled RF pass cells (not field-verified)' in text

def test_existing_interactions_remain():
 text=HTML.read_text()
 for token in ('stageCSelectRecommendation(rank)', "stageCOverlays.clear('coverage','connections','selectedConnection');", 'stageBExploreButton.click();'):
  assert token in text
