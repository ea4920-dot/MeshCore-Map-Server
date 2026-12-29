"""The Planner and Site maps stay inside the terrain (static/js/terrain-area.js)."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "static/js"

HARNESS = """
const fs=require('fs'),assert=require('assert/strict'),source=fs.readFileSync(process.argv[1],'utf8');
async function load(reply){
 globalThis.window={};globalThis.fetch=reply;
 globalThis.L={latLngBounds:(a,b)=>({contains:([lat,lon])=>lat>=a[0]&&lat<=b[0]&&lon>=a[1]&&lon<=b[1]})};
 (0,eval)(source);await window.terrainArea.ready;return window.terrainArea;
}
const ok=body=>async()=>({ok:true,json:async()=>body});
(async()=>{
 const bounds={south:51,north:52,west:-3,east:-1},far=[51.4,-.8],near=[51.5,-1.8];
 let t=await load(ok({available:true,bounds}));
 assert.equal(t.contains(near),true);assert.equal(t.contains(far),false);
 t=await load(ok({available:true,bounds,area:{...bounds,east:0}}));assert.equal(t.contains(far),true);
 // No terrain, a bad answer or no connection must leave the maps as they were.
 for(const reply of [ok({available:false}),ok({available:true,bounds:{}}),async()=>({ok:false}),async()=>{throw Error('offline')}]){
  t=await load(reply);assert.equal(t.contains(far),true);await t.limit({});await t.outline({});
 }
})().catch(e=>{console.error(e);process.exit(1)});
"""


def test_limits_only_when_terrain_is_known():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    result = subprocess.run([node, "-e", HARNESS, str(JS / "terrain-area.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_planner_and_site_are_limited_but_the_coverage_map_is_not():
    html = (ROOT / "templates/index.html").read_text(encoding="utf-8")
    assert html.index("smooth-zoom.js") < html.index("terrain-area.js") < html.index("reception-map.js")
    planner = (JS / "repeater-planner.js").read_text(encoding="utf-8")
    reception = (JS / "reception-map.js").read_text(encoding="utf-8")
    assert "terrainArea.limit(labMap)" in planner and "terrainArea.limit(map)" in planner
    assert "terrainArea.outline(map)" in reception and "terrainArea.limit" not in reception
