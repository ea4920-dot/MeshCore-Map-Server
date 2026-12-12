from pathlib import Path
import shutil
import subprocess
import pytest

SOURCE = Path(__file__).resolve().parents[1] / 'static/js/repeater-planner.js'


def run_js(start, end, harness):
    if not shutil.which('node'):
        pytest.skip('Node.js unavailable')
    text = SOURCE.read_text()
    js = text[text.index(start):text.index(end, text.index(start))]
    result = subprocess.run(['node', '-e', js + '\n' + harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_crc_rf_independent_of_geometry():
    run_js('function pathKind(', 'function drawBackhaulPaths()', '''
const p={public_key:'r',terrain_status:'terrain_unavailable',fresnel_status:'unassessed',rf_diagnostics:{propagation_model:'crc_p1812',status:'calculated'}};
const choice=(margin,pass)=>({paths:[{public_key:'r',terrain_status:p.terrain_status,minimum_margin_db:margin,screened_plausible:pass}]});
for(const [margin,pass,want] of [[12,true,'clear'],[-1,false,'blocked'],[null,true,'unknown'],[NaN,true,'unknown'],[12,undefined,'unknown']]){
 if(pathKind(p,choice(margin,pass))!==want)throw Error(want);
}
''')


def test_coverage_uncertainty_labels():
    run_js('function compareClassify(', 'function updateCompareVisibility()', '''
for(const [e,p,kind] of [['pass','unknown','existing'],['pass','unassessed','existing'],['unknown','pass','proposed'],['unassessed','pass','proposed'],['unknown','unassessed','unknown']]){
 const r=compareClassify({existing_state:e,proposed_local_state:p});
 if(r.kind!==kind||!r.unresolved)throw Error(JSON.stringify(r));
 if((e==='unassessed'||p==='unassessed')&&!r.label.includes('not assessed'))throw Error(r.label);
}
''')
