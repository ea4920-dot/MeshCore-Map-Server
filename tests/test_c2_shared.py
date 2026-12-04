from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_shared_leaflet_rendering():
    text=HTML.read_text()
    assert 'function plannerDrawCoverageCell(' in text
    assert 'plannerDrawCoverageCell(cell,layers.coverageAssessment,{legacy:true,label,color})' in text
    assert 'plannerDrawCoverageCell(cell,stageCInspectionLayer)' in text
    assert 'plannerDrawTerrainPath(site,link,stageCConnectionLayer)' in text
    assert "stageCOverlays.clear('coverage','connections','selectedConnection');" in text
    assert "if(cell.proposed_local_state!=='pass'||!cell.geometry)continue" in text
    assert 'function stageCSelectRecommendation(' in text
