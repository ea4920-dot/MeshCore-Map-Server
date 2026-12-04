from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_all_terrain_paths_and_selected_path_layers_are_separate():
    text = HTML.read_text()
    assert 'const stageCSelectedConnectionLayer=L.layerGroup().addTo(labMap)' in text
    assert "const color=link.status==='terrain_clear'?'#47d18c':link.status==='terrain_blocked'?'#ff8580':'#94a3b8'" in text
    assert 'plannerDrawTerrainPath(site,link,stageCConnectionLayer);' in text
    assert '.addTo(stageCSelectedConnectionLayer);' in text
    assert "stageCOverlays.clear('selectedConnection');" in text
    assert '++stageCInspectionVersion;stageCFinalSites.clear();' in text
    assert 'stageCOverlays.clear();' in text

def test_selected_site_coordinates_and_coverage_preserved():
    text=HTML.read_text()
    assert '[[site.lat,site.lon],[link.lat,link.lon]]' in text
    assert 'settings.proposed_repeater.coordinates=[site.lat,site.lon]' in text
    assert "if(cell.proposed_local_state!=='pass'||!cell.geometry)continue" in text
