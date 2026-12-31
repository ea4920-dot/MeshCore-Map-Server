"""The reach line is a real line, so it stays thin however far the map is zoomed in."""
from pathlib import Path
import shutil
import subprocess

import pytest

JS = Path(__file__).resolve().parents[1] / "static/js/site-heatmap.js"

HARNESS = """
const fs=require('fs'),assert=require('assert/strict'),lines=[],images=[];
const context={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){},fillRect(){}};
globalThis.window={};globalThis.localStorage={getItem:()=>null,setItem(){}};
globalThis.document={createElement:()=>({getContext:()=>context,toDataURL:()=>'data:'})};
globalThis.L={imageOverlay:url=>(images.push(url),{}),layerGroup:parts=>({parts,addTo(){return this}}),
 polyline:(parts,options)=>(lines.push({parts,options}),{})};
(0,eval)(fs.readFileSync(process.argv[1],'utf8'));
// Signal falls evenly away from the middle: -100 dBm at half way out, where the line belongs.
const n=81,grid=new Float32Array(n*n);
for(let r=0;r<n;r++)for(let c=0;c<n;c++)grid[r*n+c]=-80-40*Math.hypot(1-2*r/(n-1),2*c/(n-1)-1);
const data={size:n,radius_km:10,sensitivity_dbm:-125,line_dbm:-100,bounds:{south:51,north:52,west:-2,east:-1}};
const map={getPane:()=>({style:{}})};
window.siteHeatmap.overlay(map,data,grid,'open');
assert.equal(images.length,1,'only the colours are a picture');
assert.equal(lines.length,2,'a light edge under a dark line');
const [edge,line]=lines.map(l=>l.options.weight);
assert.ok(line<=1.25&&edge<=3&&edge>line,`widths ${edge} and ${line}`);
assert.ok(lines.every(l=>l.options.interactive===false),'taps go through to the map');
assert.ok(lines[1].parts.length>50);
for(const [lat,lon] of lines[1].parts.flat()){
 const out=Math.hypot(lat-51.5,lon+1.5)/.5;
 assert.ok(Math.abs(out-.5)<.03,`${lat},${lon} is ${out} of the way out`);
}
// Nothing reaches: no line, and no error.
lines.length=0;window.siteHeatmap.overlay(map,data,grid.map(()=>-140),'open');
assert.ok(lines.every(l=>l.parts.length===0));
"""


def test_reach_line_is_thin_and_in_the_right_place():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    result = subprocess.run([node, "-e", HARNESS, str(JS)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
