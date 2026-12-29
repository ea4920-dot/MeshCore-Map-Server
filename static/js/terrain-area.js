'use strict';
// Keeps maps to the area covered by the server's terrain files. Load after smooth-zoom.js
// and before the maps. With no terrain, or if the check fails, maps are left unlimited.
window.terrainArea=(()=>{
 const NO_TERRAIN='No terrain data here. Choose a place inside the bright area.';
 let area=null;
 const ready=fetch('/api/terrain/status',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(status=>{
  const b=status?.available?status.area||status.bounds:null;
  if(b&&['south','west','north','east'].every(k=>Number.isFinite(b[k]))&&b.south<b.north&&b.west<b.east)
   area=L.latLngBounds([b.south,b.west],[b.north,b.east]);
  return area;
 }).catch(()=>null);
 const corners=()=>[area.getSouthWest(),area.getNorthWest(),area.getNorthEast(),area.getSouthEast()];
 // Below every other layer, and never in the way of a click.
 function backdrop(map){
  const pane=map.createPane('terrainArea');pane.style.zIndex=250;pane.style.pointerEvents='none';
  return L.svg({pane:'terrainArea',padding:.5});
 }
 const line={color:'#475569',weight:1.5,dashArray:'6 6',interactive:false};
 // Unknown until the terrain is checked, so allow it: the server still checks every request.
 const contains=point=>!area||area.contains(point);
 // A faint line only: the map still goes anywhere.
 function outline(map){return ready.then(()=>{
  if(area)L.polygon(corners(),{...line,opacity:.6,fill:false,pane:'terrainArea',renderer:backdrop(map)}).addTo(map);
 })}
 // Grey out everywhere else, and stop the map leaving the area by more than a small margin.
 function limit(map){return ready.then(()=>{
  if(!area)return;
  const world=[[-85,-360],[85,-360],[85,360],[-85,360]];
  L.polygon([world,corners()],{...line,fillColor:'#0F172A',fillOpacity:.45,pane:'terrainArea',renderer:backdrop(map)}).addTo(map);
  const reach=area.pad(.1);map.options.maxBoundsViscosity=1;let shown=false;
  // How far out fits the whole area depends on the map's size, which is zero while its tab is hidden.
  const fit=()=>{
   const size=map.getSize();if(!size.x||!size.y)return;
   map.options.minZoom=0;
   const furthest=map.getBoundsZoom(reach);
   if(!shown){shown=true;if(map.getZoom()<furthest)map.fitBounds(area,{animate:false})}
   map.setMinZoom(furthest);map.setMaxBounds(reach);
  };
  map.on('resize',fit);fit();
 })}
 return {ready,contains,outline,limit,NO_TERRAIN};
})();
