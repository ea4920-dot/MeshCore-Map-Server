"""C2.5: original and final-site paths use one Leaflet path primitive."""
from pathlib import Path
import shutil
import subprocess
import pytest

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_both_candidate_modes_use_shared_path_renderer():
    text = HTML.read_text(encoding='utf-8')
    assert 'function plannerDrawTerrainPath(origin,link,layer,' in text
    assert 'plannerDrawTerrainPath(result.candidate,connection,layers.focusConnections,{legacy:true})' in text
    assert 'plannerDrawTerrainPath(site,link,stageCConnectionLayer)' in text
    assert 'connectionLines.set(connection.connection_id,line)' in text
    assert 'if(connection.status===\'terrain_unavailable\')continue;' in text
    assert 'const stageCSelectedConnectionLayer=L.layerGroup().addTo(labMap)' in text


def test_shared_renderer_preserves_original_style_and_coordinates():
    if not shutil.which('node'):
        pytest.skip('Node.js is needed for the JavaScript behaviour check')
    text = HTML.read_text(encoding='utf-8')
    start = text.index(' function plannerDrawTerrainPath(')
    end = text.index('\n // C2.4:', start)
    function = text[start:end]
    harness = r'''
const PLANNER_STYLE={clear:'#11aa11',blocked:'#bb1111',unassessed:'#999999'};
const connectionStatusLabel=s=>s;
const drawn=[];
const L={polyline:(points,options)=>({bindPopup(popup){this.popup=popup;return this;},addTo(layer){drawn.push({points,options:options,popup:this.popup,layer});return this;}})};
const site={lat:51.5,lon:-1.7},layer={};
for(const status of ['terrain_clear','terrain_blocked','unassessed']){
 const link={lat:51.6,lon:-1.8,name:'Repeater',distance_km:2,status};
 plannerDrawTerrainPath(site,link,layer,{legacy:true});
 plannerDrawTerrainPath(site,link,layer);
}
if(drawn.length!==6)throw Error('missing paths');
for(let i=0;i<6;i++){
 const d=drawn[i];
 if(JSON.stringify(d.points)!==JSON.stringify([[51.5,-1.7],[51.6,-1.8]]))throw Error('incorrect coordinates');
 if(d.layer!==layer)throw Error('incorrect layer');
}
for(let i=0;i<3;i++){
 const old=drawn[2*i],newer=drawn[2*i+1];
 if(old.options.color!==['#11aa11','#bb1111','#999999'][i])throw Error('legacy colours changed');
 if(newer.options.color!==['#47d18c','#ff8580','#94a3b8'][i])throw Error('final colours changed');
 if(old.options.weight!==1.5||old.options.opacity!==.72)throw Error('legacy style changed');
}
'''
    result = subprocess.run(['node', '-e', function + '\n' + harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
