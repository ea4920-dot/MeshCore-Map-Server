from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_final_site_coordinates_drive_both_assessments():
    text=HTML.read_text()
    assert 'settings.proposed_repeater.coordinates=[site.lat,site.lon]' in text
    assert 'candidate:{lat:site.lat,lon:site.lon}' in text
    assert "fetchJson('/api/lab/connections',connectionBody)" in text
def test_terrain_details_visible_and_clickable():
    text=HTML.read_text()
    assert "const list=document.createElement('details');list.open=true;" in text
    assert "const terrain=connectionStatusLabel(link.status);" in text
    assert 'labMap.fitBounds(line.getBounds()' in text
    assert "stageCOverlays.clear('coverage','connections','selectedConnection');" in text
def test_preliminary_markers_not_mixed_with_final():
    text=HTML.read_text()
    assert "if(stageCUnifiedActive&&!$('stageCShowPreliminary').classList.contains('active'))" in text
    assert 'labMap.removeLayer(layers.candidates);' in text
