
'use strict';
const $=id=>document.getElementById(id);
const map=L.map('map',{preferCanvas:true}).setView([54.5,-2.5],6);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(map);
const dotLayer=L.layerGroup().addTo(map),overlapLayer=L.layerGroup().addTo(map),repeaterLayer=L.layerGroup().addTo(map);
const d3ConfidenceLayer=L.layerGroup().addTo(map);
// SVG, not canvas: the canvas renderer leaves hairline artefacts between small filled cells.
const d3Renderer=L.svg({padding:.3});
const canvas=L.canvas({padding:.3});
let allPoints=[],heard=[],requestVersion=0,firstLoad=true;
const selected=new Set(),MAX_SELECTED=8;
// Eight clearly different colours, one per selected repeater. The overlap ring
// colour is deliberately not one of them.
const palette=['#2563EB','#F59E0B','#10B981','#7C3AED','#DC2626','#22D3EE','#A3E635','#92400E'];
const OVERLAP_COLOR='#DB2777',OVERLAP_SPACING_PX=16;
const slots=new Map();
const color=r=>r>=-90?'#00E599':r>=-110?'#F59E0B':r>=-120?'#FB923C':'#EF4444';
// A repeater keeps its colour until it is deselected.
function repeaterColor(key){
 for(const old of [...slots.keys()])if(!selected.has(old))slots.delete(old);
 if(!selected.has(key))return '#64748B';
 if(!slots.has(key)){const used=new Set(slots.values());slots.set(key,palette.findIndex((_,i)=>!used.has(i)))}
 return palette[slots.get(key)];
}
// Two repeaters can share a name, so add the start of the ID when they do.
function displayName(r){
 const twins=heard.filter(x=>x.name===r.name);if(twins.length<2)return r.name;
 let n=4;while(n<12&&twins.some(x=>x!==r&&x.public_key.slice(0,n)===r.public_key.slice(0,n)))n+=2;
 return r.name+' ('+r.public_key.slice(0,n).toUpperCase()+')';
}
// Stronger signals are a little more solid, but every dot keeps its colour.
function opacity(rssi){return .7+(Math.max(-125,Math.min(-80,rssi))+125)/45*.3}
function escapeHTML(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function evidenceLabel(p){const by=p.match_method==='location'?' (ID and distance)':p.match_method==='id'?' (unique ID)':'';return p.evidence+by}
function cellSize(){const z=map.getZoom();return z>=15?.00045:z>=12?.001:z>=9?.004:.016}
function render(){
 dotLayer.clearLayers();overlapLayer.clearLayers();repeaterLayer.clearLayers();
 const points=allPoints.filter(p=>Number.isFinite(p.rssi)&&(!selected.size||selected.has(p.repeater_key)));
 const cellDeg=cellSize(),cells=new Map();
 for(const p of points){
  const key=Math.floor(p.lat/cellDeg)+','+Math.floor(p.lon/cellDeg);
  let c=cells.get(key);if(!c){c={lat:0,lon:0,sum:0,count:0,d1Count:0,otherCount:0,perRepeater:new Map()};cells.set(key,c)}
  c.lat+=p.lat;c.lon+=p.lon;c.sum+=p.rssi;c.count++;if(p.d1_tagged)c.d1Count++;else c.otherCount++;
  if(p.repeater_key){let x=c.perRepeater.get(p.repeater_key);if(!x){x={sum:0,count:0};c.perRepeater.set(p.repeater_key,x)}x.sum+=p.rssi;x.count++}
 }
 // Receptions are drawn as dots. Points closer together than ~4 screen pixels
 // are merged into one dot (mean RSSI), so a zoomed-out map stays fast and
 // readable; zoomed in, every reception has its own dot.
 const dotDeg=4*360/(256*Math.pow(2,map.getZoom())),dots=new Map();
 for(const p of points){
  const key=Math.floor(p.lat/dotDeg)+','+Math.floor(p.lon/dotDeg)+','+(p.d1_tagged?1:0)+','+(selected.size?p.repeater_key:'');
  const d=dots.get(key);
  if(d){d.lat+=p.lat;d.lon+=p.lon;d.sum+=p.rssi;d.count++;continue}
  dots.set(key,{lat:p.lat,lon:p.lon,sum:p.rssi,count:1,first:p});
 }
 for(const d of dots.values()){
  const p=d.first,avg=d.sum/d.count;
  const tint=!p.d1_tagged?'#A78BFA':selected.size?repeaterColor(p.repeater_key):color(avg);
  const popup=d.count===1
   ?'RSSI: '+p.rssi+' dBm<br>SNR: '+(p.snr??'--')+' dB<br>Survey: '+(p.d1_tagged?'D1-tagged GPS':'Other / legacy')+'<br>Evidence: '+escapeHTML(evidenceLabel(p))+'<br>Hash width: '+(p.hash_width??'--')+' bytes<br>Time: '+escapeHTML(p.ts||'--')
   :d.count+' receptions here<br>Mean RSSI: '+avg.toFixed(1)+' dBm<br>Survey: '+(p.d1_tagged?'D1-tagged GPS':'Other / legacy')+'<br>Zoom in to see each reception.';
  L.circleMarker([d.lat/d.count,d.lon/d.count],{radius:selected.size?4:3,color:'#101820',fillColor:tint,fillOpacity:selected.size?opacity(avg):.8,weight:1.25,renderer:canvas})
   .bindPopup(popup).addTo(dotLayer);
 }
 let overlaps=0;const rings=[];
 if(selected.size>1){
  for(const c of cells.values()){
   if(c.perRepeater.size<2)continue;
   overlaps++;
   if($('overlap').checked){
    const lat=c.lat/c.count,lon=c.lon/c.count;
    const names=[...c.perRepeater.keys()].map(key=>{const r=heard.find(x=>x.public_key===key);return r?displayName(r):key.slice(0,8)});
    // Cells can be smaller than a ring on screen, so do not stack rings.
    const at=map.project([lat,lon]);
    if(rings.some(other=>other.distanceTo(at)<OVERLAP_SPACING_PX))continue;
    rings.push(at);
    L.circleMarker([lat,lon],{radius:8,color:OVERLAP_COLOR,weight:2,fill:false,renderer:canvas})
     .bindPopup('Observed overlap: '+c.perRepeater.size+' repeaters in this sampled cell.<br>'+names.map(escapeHTML).join('<br>')+'<br>Not a predicted coverage area.').addTo(overlapLayer);
   }
  }
 }
 // Heard-only markers: D2 augments the existing reception map, never the planner.
 if(window.d2MapUI)window.d2MapUI.renderMarkers(repeaterLayer,heard,selected);
 else for(const r of heard){
  if(selected.size&&!selected.has(r.public_key))continue;
  if(r.lat==null||r.lon==null||(r.lat===0&&r.lon===0))continue;
  L.circleMarker([r.lat,r.lon],{radius:6,color:'#101820',fillColor:'#F59E0B',fillOpacity:.9,weight:2})
   .bindPopup(escapeHTML(r.name)+'<br>Likely last-hop reception (not verified)').addTo(repeaterLayer);
 }
 const avg=points.length?(points.reduce((s,p)=>s+p.rssi,0)/points.length).toFixed(1):'--';
 $('summary').textContent=points.length+' RX · '+cells.size+' sampled cells · mean '+avg+' dBm';
 $('overlapCount').textContent=selected.size>1?overlaps+' observed overlap cells':'';
}
function renderSelected(){
 const container=$('selected');container.replaceChildren();
 if(!selected.size){const t=document.createElement('span');t.className='muted';t.textContent='All receptions (no repeater filter)';container.appendChild(t)}
 for(const key of selected){
  const r=heard.find(x=>x.public_key===key);if(!r)continue;
  const chip=document.createElement('span');chip.className='chip';
  const dot=document.createElement('span');dot.className='swatch';dot.style.background=repeaterColor(key);
  const label=document.createElement('span');label.textContent=displayName(r);
  const remove=document.createElement('button');remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','Remove '+r.name);remove.onclick=()=>toggle(key);
  chip.append(dot,label,remove);container.appendChild(chip);
 }
 $('selectionCount').textContent=selected.size+' / 8 selected';
}
function renderChoices(){
 const query=$('search').value.trim().toLocaleLowerCase();const box=$('choices');box.replaceChildren();
 const matches=heard.filter(r=>r.name.toLocaleLowerCase().includes(query)||r.public_key.startsWith(query)).slice(0,100);
 for(const r of matches){
  const b=document.createElement('button');b.type='button';b.className='choice';
  const dot=document.createElement('span');dot.className='swatch';dot.style.background=repeaterColor(r.public_key);
  const name=document.createElement('span');name.textContent=(selected.has(r.public_key)?'✓ ':'')+displayName(r);
  const count=document.createElement('small');count.textContent=r.likely_count+' RX';
  b.append(dot,name,count);b.onclick=()=>{toggle(r.public_key);$('search').value='';renderChoices()};box.appendChild(b);
 }
 if(!matches.length){const x=document.createElement('div');x.className='muted';x.style.padding='10px';x.textContent='No matching heard repeaters';box.appendChild(x)}
 box.hidden=false;$('search').setAttribute('aria-expanded','true');
}
function toggle(key){
 if(selected.has(key)){selected.delete(key);$('limitNote').textContent=''}
 else if(selected.size>=MAX_SELECTED){$('limitNote').textContent='Maximum 8 repeaters selected';return}
 else{selected.add(key);$('limitNote').textContent=''}
 renderSelected();renderChoices();render();
}
async function load(){
 const version=++requestVersion;$('status').textContent='Loading...';
 try{
  const sid=$('session').value,q=new URLSearchParams();if(sid)q.set('session',sid);
  q.set('period',$('coveragePeriod').value);q.set('d1_only',$('showOtherEvidence').checked?'0':'1');
  const res=await fetch('/api/coverage?'+q.toString(),{cache:'no-store'});
  if(!res.ok)throw Error('Coverage API returned HTTP '+res.status);
  const data=await res.json();if(version!==requestVersion)return;
  allPoints=data.points;heard=data.heard_repeaters;
  for(const key of [...selected])if(!heard.some(r=>r.public_key===key))selected.delete(key);
  renderSelected();if(!$('choices').hidden)renderChoices();
  $('status').textContent=data.shown+' receptions · '+heard.length+' heard repeaters'+(data.capped?' · sample limit':'');
  const f=data.evidence_filter;
  const id=data.identification,identified=id?' · '+(id.by_id+id.by_location)+' matched to a repeater':'';
  $('coverageEvidenceSummary').textContent=f?f.d1_tagged_gps_receptions+' D1-tagged GPS receptions · '+f.other_receptions+' other / legacy'+identified+(f.limited?' · display capped':''):'Evidence summary unavailable';
  $('notice').textContent=data.directory_count?'D1-tagged GPS evidence is not necessarily C3 ranking input. Likely last-hop is estimated. Sampled cells do not imply continuous coverage.':'No server repeater directory imported yet. Reception dots remain available; ask the server administrator to import the type-2 directory.';
   render();
   // Planner context is independently loaded; do not couple it to map filters.
   if(firstLoad&&allPoints.length){map.fitBounds(L.latLngBounds(allPoints.map(p=>[p.lat,p.lon])).pad(.08));firstLoad=false}
 }catch(err){if(version===requestVersion)$('status').textContent=err.message}
}
// D3 confidence is an explicit, bounded hypothetical-site inspection.
// It never changes the existing reception dots or C3 recommendation ranking.
let d3Run=0;
// The server allows at most 200 squares per check, so smaller squares cover a
// smaller area around the map centre instead of costing more RF work.
function d3AreaKm(cellSize){return cellSize>=1000?10:cellSize*12/1000}
function d3UpdateAreaText(){
 const cell=Number($('d3CellSize').value),km=d3AreaKm(cell);
 $('d3AreaText').textContent=km+' km × '+km+' km, '+(cell>=1000?'1 km':cell+' m')+' RF cells';
}
// Draw each RF cell as one slightly inset square, so cells read as separate
// small squares. The server can return a cell as several pieces (e.g. two
// triangles); a square clipped to the area is convex, so the convex hull of
// all its points is the whole cell as one outline.
function d3InsetGeometry(geometry){
 const pts=[];
 const polys=geometry.type==='Polygon'?[geometry.coordinates]:geometry.type==='MultiPolygon'?geometry.coordinates:[];
 for(const poly of polys)for(const [x,y] of poly[0]||[])pts.push([x,y]);
 if(pts.length<3)return geometry;
 pts.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
 const cross=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]);
 const lower=[],upper=[];
 for(const p of pts){while(lower.length>=2&&cross(lower[lower.length-2],lower[lower.length-1],p)<=0)lower.pop();lower.push(p)}
 for(let i=pts.length-1;i>=0;i--){const p=pts[i];while(upper.length>=2&&cross(upper[upper.length-2],upper[upper.length-1],p)<=0)upper.pop();upper.push(p)}
 const hull=lower.slice(0,-1).concat(upper.slice(0,-1));
 if(hull.length<3)return geometry;
 let cx=0,cy=0;for(const [x,y] of hull){cx+=x;cy+=y}cx/=hull.length;cy/=hull.length;
 const ring=hull.map(([x,y])=>[cx+(x-cx)*.82,cy+(y-cy)*.82]);ring.push(ring[0]);
 return {type:'Polygon',coordinates:[ring]};
}
const d3Colors={observed_and_modelled:'#00E599',observed_only:'#38BDF8',
                modelled_only:'#60A5FA',insufficient_evidence:'#64748B'};
$('d3Assess').onclick=async()=>{
 const height=Number($('d3Height').value),centre=map.getCenter();
 if(!Number.isFinite(height)||height<1||height>30){$('d3ConfidenceMessage').textContent='Enter a height from 1 to 30 m.';return}
 if(map.getZoom()<10){$('d3ConfidenceMessage').textContent='Zoom in to at least level 10 before assessing a local area.';return}
 const v=++d3Run;d3ConfidenceLayer.clearLayers();$('d3Assess').disabled=true;
 $('d3ConfidenceMessage').textContent='Assessing hypothetical RF coverage and stored packet evidence…';
 const cellSize=Number($('d3CellSize').value),halfKm=d3AreaKm(cellSize)/2;
 const dLat=halfKm/111.195,dLon=halfKm/(111.195*Math.max(.2,Math.cos(centre.lat*Math.PI/180)));
 const area={south:centre.lat-dLat,north:centre.lat+dLat,west:centre.lng-dLon,east:centre.lng+dLon};
 const radio={transmit_power_dbm:22,transmit_antenna_gain_dbi:3,receive_antenna_gain_dbi:3,
              transmit_system_loss_db:.5,receive_system_loss_db:.5,receiver_sensitivity_dbm:-125};
 const payload={boundary:area,cell_size_m:cellSize,max_cells:200,max_path_evaluations:400,
   active_repeater_ids:null,proposed_repeater:{coordinates:[centre.lat,centre.lng],antenna_height_m:height,radio_profile:radio},
   receiver_antenna_height_m:2,receiver_radio_profile:radio,radio_frequency_mhz:869.618,
   fresnel_clearance_fraction:.6,required_link_margin_db:0,direction:'bidirectional'};
 try{
  const response=await fetch('/api/d3/coverage-confidence',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  const data=await response.json();if(v!==d3Run)return;
  if(!response.ok)throw Error(data.detail||data.error||'HTTP '+response.status);
  if(!Array.isArray(data.cells)||!data.summary)throw Error('Invalid confidence response');
  for(const cell of data.cells){
   if(!cell.geometry)continue;
   const color=d3Colors[cell.classification]||'#64748B';
   L.geoJSON({type:'Feature',geometry:d3InsetGeometry(cell.geometry),properties:{}},{renderer:d3Renderer,style:{stroke:false,fillColor:color,fillOpacity:.55},
    onEachFeature:(_,shape)=>shape.bindPopup(
      '<strong>Coverage confidence (not verified)</strong><br>'+escapeHTML(cell.classification.replaceAll('_',' '))+
      '<br>RF model: '+escapeHTML(cell.model_state)+
      '<br>GPS-qualified receptions: '+Number(cell.observed_packet_count||0)+
      '<br>Recent: '+Number(cell.recent_packet_count||0)+' · Historical: '+Number(cell.historical_packet_count||0)+
      '<br>Recent distinct D1 survey IDs: '+Number(cell.recent_distinct_d1_surveys||0)+
      '<br>Evidence: '+escapeHTML(cell.evidence_quality||'unknown')+
      '<br>Model and packet evidence are not proof of continuous coverage.')}).addTo(d3ConfidenceLayer);
  }
  if(!$('d3Visible').checked)map.removeLayer(d3ConfidenceLayer);
  const partial=data.summary.observation_scan?.sampled||data.model_status!=='available';
  $('d3ConfidenceMessage').textContent=data.cells.length+' hypothetical RF cells · '+
    (partial?'Partial scan/model; unknown areas remain unknown.':'Bounded observation scan; absence of packets is unknown.')+
    ' Click a cell for details.';
 }catch(error){if(v===d3Run)$('d3ConfidenceMessage').textContent='Confidence assessment unavailable: '+error.message}
 finally{if(v===d3Run)$('d3Assess').disabled=false}
};
$('d3CellSize').onchange=d3UpdateAreaText;
$('d3Visible').onchange=()=>{if($('d3Visible').checked)map.addLayer(d3ConfidenceLayer);else map.removeLayer(d3ConfidenceLayer)};
$('d3Clear').onclick=()=>{++d3Run;d3ConfidenceLayer.clearLayers();$('d3Assess').disabled=false;$('d3ConfidenceMessage').textContent='Confidence cells cleared.'};
$('session').onchange=()=>{firstLoad=true;load()};
$('coveragePeriod').onchange=()=>{firstLoad=true;load()};
$('showOtherEvidence').onchange=()=>{firstLoad=true;load()};
$('search').oninput=renderChoices;$('search').onfocus=renderChoices;
document.addEventListener('click',e=>{if(!$('repeaterChooser').contains(e.target)){$('choices').hidden=true;$('search').setAttribute('aria-expanded','false')}});
$('clear').onclick=()=>{selected.clear();$('search').value='';$('choices').hidden=true;$('limitNote').textContent='';renderSelected();render()};
$('overlap').onchange=render;
map.on('zoomend',render);
(async()=>{try{const r=await fetch('/api/sessions');if(!r.ok)throw Error('Sessions unavailable');const sessions=await r.json();for(const s of sessions)$('session').add(new Option(s.id+' ('+s.packets+' RX)',s.id));await load()}catch(e){$('status').textContent=e.message}})();
