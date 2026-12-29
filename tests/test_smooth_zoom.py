"""Smooth movement shared by the three maps (static/js/smooth-zoom.js)."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "static/js/smooth-zoom.js"

# Just enough of Leaflet to load the script and run its zoom steps.
HARNESS = """
const fs=require('fs'),assert=require('assert/strict');
function load(reduced){
 const options={};let handler=null;
 globalThis.window={matchMedia:()=>({matches:reduced})};
 globalThis.L={GridLayer:{mergeOptions(){}},Handler:{extend:h=>h},Canvas:{include(){}},Map:{prototype:{_stop(){}},include(){},
  mergeOptions:o=>Object.assign(options,o),addInitHook:(_,name,h)=>{handler=h}}};
 (0,eval)(fs.readFileSync(process.argv[1],'utf8'));
 return {options,handler};
}
function zoomTo(handler,from,target){
 let zoom=from,steps=0;const p={subtract:()=>p,divideBy:()=>p};
 const map={options:{},getZoom:()=>zoom,project:()=>p,unproject:()=>p,getSize:()=>p,_move:(_,z)=>{zoom=z}};
 const self={_map:map,_target:target,_point:p,_anchor:p};
 do steps++;while(handler._zoomStep.call(self,16)&&steps<500);
 return {zoom,steps};
}
const {options,handler}=load(false);
assert.equal(options.zoomSnap,0);assert.equal(options.scrollWheelZoom,false);
const eased=zoomTo(handler,10,10.384);
assert.equal(eased.zoom,10.384);          // stops where it was left, not on a whole level
assert.ok(eased.steps>5&&eased.steps<60); // and takes several frames to get there
const calm=load(true);
assert.equal(calm.options.zoomAnimation,false);
assert.deepEqual(zoomTo(calm.handler,10,10.384),{zoom:10.384,steps:1});
"""


def test_loads_after_leaflet_and_before_every_map():
    html = (ROOT / "templates/index.html").read_text(encoding="utf-8")
    assert html.count("/static/js/smooth-zoom.js?v=") == 1
    order = [html.index(name) for name in ("dist/leaflet.js", "js/smooth-zoom.js", "js/reception-map.js", "js/repeater-planner.js")]
    assert order == sorted(order)


def test_stops_at_any_zoom_and_respects_reduced_motion():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    result = subprocess.run([node, "-e", HARNESS, str(SCRIPT)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
