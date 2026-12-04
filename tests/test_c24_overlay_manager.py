from pathlib import Path
import re
import subprocess

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_overlay_manager_wired_to_site_lifecycle():
    text = HTML.read_text(encoding='utf-8')
    assert 'function plannerCreateOverlayManager(groups)' in text
    assert "stageCOverlays.clear('coverage','connections','selectedConnection');" in text
    assert "stageCOverlays.clear('selectedConnection');" in text
    assert 'stageCOverlays.clear();' in text
    assert 'plannerDrawTerrainPath(site,link,stageCConnectionLayer);' in text
    assert 'plannerDrawCoverageCell(cell,stageCInspectionLayer)' in text
    assert '++stageCInspectionVersion' in text
    assert 'stageCSelectedConnectionLayer=L.layerGroup().addTo(labMap)' in text


def test_overlay_manager_selective_clear_and_unknown_names():
    text = HTML.read_text(encoding='utf-8')
    match = re.search(r' function plannerCreateOverlayManager\(groups\)\{.*?\n \}', text, re.S)
    assert match, 'Shared overlay manager not found'
    script = match.group(0) + '''
const calls={coverage:0,connections:0,selectedConnection:0};
const groups=Object.fromEntries(Object.keys(calls).map(name=>[name,{clearLayers(){calls[name]++}}]));
const mgr=plannerCreateOverlayManager(groups);
mgr.clear('coverage');
if(calls.coverage!==1||calls.connections!==0||calls.selectedConnection!==0)throw Error('selective clear failed');
mgr.clear();
if(calls.coverage!==2||calls.connections!==1||calls.selectedConnection!==1)throw Error('full clear failed');
if(mgr.layer('connections')!==groups.connections)throw Error('layer lookup failed');
let rejected=false;try{mgr.clear('missing')}catch(e){rejected=true}
if(!rejected)throw Error('unknown layer accepted');
'''
    result = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
