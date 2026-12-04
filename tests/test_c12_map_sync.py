from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_single_ranked_map_layer():
 t=HTML.read_text()
 assert 'stageCRecommendationLayer=L.layerGroup()' in t
 assert 'stageCRecommendationMarkers.set(rank,marker)' in t
 assert 'stageCRecommendationRows.set(rank,entry)' in t
 assert "stageCSelectRecommendation(rank)" in t
 assert "marker.on('click',()=>stageCSelectRecommendation(rank,false))" in t
def test_preliminary_markers_opt_in():
 t=HTML.read_text()
 assert 'labMap.removeLayer(layers.candidates)' in t
 assert 'stageCShowPreliminaryMarkers(!panel.hidden)' in t
 assert "$('stageBExploreMarkers').disabled=true" in t
 assert 'stageCResetMap();' in t
