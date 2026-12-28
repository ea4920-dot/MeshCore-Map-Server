"""Smooth wheel and trackpad zoom shared by the three maps (static/js/smooth-zoom.js)."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "static/js/smooth-zoom.js"

# Just enough of Leaflet to load the script and reach its zoom handler.
HARNESS = """
const fs=require('fs'),assert=require('assert/strict');
function load(reduced){
 const options={};let handler=null;
 globalThis.window={matchMedia:()=>({matches:reduced})};
 globalThis.L={GridLayer:{mergeOptions(){}},Handler:{extend:h=>h},Map:{prototype:{_stop(){}},include(){},
  mergeOptions:o=>Object.assign(options,o),addInitHook:(_,name,h)=>{handler=h}}};
 (0,eval)(fs.readFileSync(process.argv[1],'utf8'));
 return {options,handler};
}
const {options,handler}=load(false);
assert.equal(options.smoothWheelZoom,true);assert.equal(options.scrollWheelZoom,false);
const rest=(start,target,lean=0)=>handler._restingZoom.call({_start:start,_target:target,_lean:lean,_map:{getMinZoom:()=>0,getMaxZoom:()=>19}});
assert.equal(rest(10,10.7),11);   // one wheel notch in
assert.equal(rest(10,9.3),9);     // one notch out
assert.equal(rest(10,10.05),11);  // a gentle scroll still moves one level
assert.equal(rest(10,12.86),13);  // four quick notches
assert.equal(rest(10,11.4),11);  // a pinch rests on the nearest level
assert.equal(rest(10,11.4,.25),12); // a wheel leans the way it is going
assert.equal(rest(10,10),10);     // scrolled there and back
assert.equal(rest(19,19),19);assert.equal(rest(0,0),0);
const calm=load(true);
assert.equal(calm.handler,null);assert.equal(calm.options.zoomAnimation,false);
assert.ok(!('scrollWheelZoom' in calm.options)); // Leaflet's own wheel zoom stays on
"""


def test_loads_after_leaflet_and_before_every_map():
    html = (ROOT / "templates/index.html").read_text(encoding="utf-8")
    assert html.count("/static/js/smooth-zoom.js?v=") == 1
    order = [html.index(name) for name in ("dist/leaflet.js", "js/smooth-zoom.js", "js/reception-map.js", "js/repeater-planner.js")]
    assert order == sorted(order)


def test_rests_on_whole_levels_and_respects_reduced_motion():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    result = subprocess.run([node, "-e", HARNESS, str(SCRIPT)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
