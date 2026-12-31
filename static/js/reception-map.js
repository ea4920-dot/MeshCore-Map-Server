
'use strict';
const $=id=>document.getElementById(id);
const map=L.map('map',{preferCanvas:true}).setView([54.5,-2.5],6);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(map);
terrainArea.outline(map);
const dotLayer=L.featureGroup().addTo(map),overlapLayer=L.featureGroup().addTo(map),repeaterLayer=L.layerGroup().addTo(map);
const d3ConfidenceLayer=L.layerGroup().addTo(map);
// SVG, not canvas: the canvas renderer leaves hairline artefacts between small filled cells.
const d3Renderer=L.svg({padding:.3});
const canvas=L.canvas({padding:.3});
let allPoints=[],heard=[],requestVersion=0,loading=false,firstLoad=true;
const selected=new Set(),known=new Map(),MAX_SELECTED=8;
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
 const twins=[...known.values()].filter(x=>x.name===r.name);if(twins.length<2)return r.name;
 let n=4;while(n<12&&twins.some(x=>x!==r&&x.public_key.slice(0,n)===r.public_key.slice(0,n)))n+=2;
 return r.name+' ('+r.public_key.slice(0,n).toUpperCase()+')';
}
// Stronger signals are a little more solid, but every dot keeps its colour.
function opacity(rssi){return .7+(Math.max(-125,Math.min(-80,rssi))+125)/45*.3}
function escapeHTML(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function evidenceLabel(p){const by=p.match_method==='location'?' (ID and distance)':p.match_method==='id'?' (unique ID)':'';return p.evidence+by}
// Fixed squares of about 100 m, so totals do not change with zoom.
const CELL_LAT=.0009,CELL_LON=.00145;
// Totals depend on the data and filter only; drawing depends on the view. Keeping
// them apart, and drawing only what is near the view, keeps zooming fast.
let visiblePoints=[],overlapCells=[],drawnZoom=null,drawnBounds=null;
function render(){
 map.closePopup();
 visiblePoints=allPoints.filter(p=>Number.isFinite(p.rssi)&&(!selected.size||selected.has(p.repeater_key)));
 const cells=new Map();let sum=0;
 for(const p of visiblePoints){
  sum+=p.rssi;
  const key=Math.floor(p.lat/CELL_LAT)+','+Math.floor(p.lon/CELL_LON);
  let c=cells.get(key);if(!c){c={lat:0,lon:0,count:0,repeaters:new Set()};cells.set(key,c)}
  c.lat+=p.lat;c.lon+=p.lon;c.count++;if(p.repeater_key)c.repeaters.add(p.repeater_key);
 }
 overlapCells=selected.size>1?[...cells.values()].filter(c=>c.repeaters.size>1):[];
 const avg=visiblePoints.length?(sum/visiblePoints.length).toFixed(1):'--';
 $('summary').textContent=visiblePoints.length+' receptions in '+cells.size+' squares (100 m) · average '+avg+' dBm';
 $('overlapCount').textContent=selected.size>1?overlapCells.length+' squares heard two or more chosen repeaters':'';
 drawReceptions();drawRepeaters();
}
function dotPopup(d){
 const p=d.first;
 return d.count===1
  ?'RSSI: '+p.rssi+' dBm<br>SNR: '+(p.snr??'--')+' dB<br>Evidence: '+escapeHTML(evidenceLabel(p))+'<br>Hash width: '+(p.hash_width??'--')+' bytes<br>Time: '+escapeHTML(p.ts||'--')
  :d.count+' receptions here<br>Mean RSSI: '+(d.sum/d.count).toFixed(1)+' dBm<br>Zoom in to see each reception.';
}
function overlapPopup(c){
 const names=[...c.repeaters].map(key=>{const r=known.get(key);return r?displayName(r):key.slice(0,8)});
 return 'Observed overlap: '+names.length+' repeaters heard within about 100 m.<br>'+names.map(escapeHTML).join('<br>')+'<br>Not a predicted coverage area.';
}
// Each kind of dot is drawn once, then stamped: far cheaper than outlining and
// filling thousands of circles at every zoom.
const stamps=new Map();
function stamp(tint,radius,alpha){
 const key=tint+radius+'/'+alpha;let image=stamps.get(key);
 if(image)return image;
 const scale=2,size=2*radius+4;image=document.createElement('canvas');image.width=image.height=size*scale;
 const pen=image.getContext('2d');pen.scale(scale,scale);pen.beginPath();pen.arc(size/2,size/2,radius,0,2*Math.PI);
 pen.globalAlpha=alpha;pen.fillStyle=tint;pen.fill();pen.globalAlpha=1;pen.lineWidth=1.25;pen.strokeStyle='#101820';pen.stroke();
 stamps.set(key,image);return image;
}
const Dot=L.CircleMarker.extend({_updatePath(){
 const {_ctx:pen,_drawing:drawing}=this._renderer;if(!drawing||this._empty())return;
 const o=this.options,size=2*o.radius+4;
 pen.globalAlpha=1;pen.drawImage(stamp(o.fillColor,o.radius,o.fillOpacity),this._point.x-size/2,this._point.y-size/2,size,size);
}});
function drawReceptions(){
 dotLayer.clearLayers();overlapLayer.clearLayers();
 drawnZoom=map.getZoom();drawnBounds=map.getBounds().pad(.3);
 const south=drawnBounds.getSouth(),north=drawnBounds.getNorth(),west=drawnBounds.getWest(),east=drawnBounds.getEast();
 const near=(lat,lon)=>lat>=south&&lat<=north&&lon>=west&&lon<=east;
 // Receptions are drawn as dots. Points closer together than ~4 screen pixels
 // are merged into one dot (mean RSSI), so a zoomed-out map stays fast and
 // readable; zoomed in, every reception has its own dot.
 const dotDeg=4*360/(256*Math.pow(2,drawnZoom)),dots=new Map();
 for(const p of visiblePoints){
  if(!near(p.lat,p.lon))continue;
  const key=Math.floor(p.lat/dotDeg)+','+Math.floor(p.lon/dotDeg)+','+(selected.size?p.repeater_key:'');
  const d=dots.get(key);
  if(d){d.lat+=p.lat;d.lon+=p.lon;d.sum+=p.rssi;d.count++;continue}
  dots.set(key,{lat:p.lat,lon:p.lon,sum:p.rssi,count:1,first:p});
 }
 for(const d of dots.values()){
  const avg=d.sum/d.count,tint=selected.size?repeaterColor(d.first.repeater_key):color(avg);
  const marker=new Dot([d.lat/d.count,d.lon/d.count],{radius:selected.size?4:3,fillColor:tint,fillOpacity:selected.size?Math.round(opacity(avg)*20)/20:.8,weight:1.25,renderer:canvas});
  marker.popupText=()=>dotPopup(d);dotLayer.addLayer(marker);
 }
 if(!$('overlap').checked)return;
 const rings=[];
 for(const c of overlapCells){
  const lat=c.lat/c.count,lon=c.lon/c.count;
  if(!near(lat,lon))continue;
  // Squares can be smaller than a ring on screen, so do not stack rings.
  const at=map.project([lat,lon]);
  if(rings.some(other=>other.distanceTo(at)<OVERLAP_SPACING_PX))continue;
  rings.push(at);
  const ring=L.circleMarker([lat,lon],{radius:8,color:OVERLAP_COLOR,weight:2,fill:false,renderer:canvas});
  ring.popupText=()=>overlapPopup(c);overlapLayer.addLayer(ring);
 }
}
function drawRepeaters(){
 repeaterLayer.clearLayers();
 // Heard-only markers; location confirmations never change the planner.
 if(window.d2MapUI)window.d2MapUI.renderMarkers(repeaterLayer,heard,selected);
 else for(const r of heard){
  if(selected.size&&!selected.has(r.public_key))continue;
  if(r.lat==null||r.lon==null||(r.lat===0&&r.lon===0))continue;
  L.circleMarker([r.lat,r.lon],{radius:6,color:'#101820',fillColor:'#F59E0B',fillOpacity:.9,weight:2})
   .bindPopup(escapeHTML(r.name)+'<br>Likely last-hop reception (not verified)').addTo(repeaterLayer);
 }
}
// One popup, filled when a dot is tapped, instead of one prepared for every dot.
function openReception(e){
 L.DomEvent.stopPropagation(e);
 L.popup().setLatLng(e.layer.getLatLng()).setContent(e.layer.popupText()).openOn(map);
}
dotLayer.on('click',openReception);overlapLayer.on('click',openReception);
function renderSelected(){
 const container=$('selected');container.replaceChildren();
 if(!selected.size){const t=document.createElement('span');t.className='muted';t.textContent='All receptions (no repeater filter)';container.appendChild(t)}
 for(const key of selected){
  const r=known.get(key);if(!r)continue;
  const missing=!heard.some(x=>x.public_key===key);
  const chip=document.createElement('span');chip.className='chip';
  const dot=document.createElement('span');dot.className='swatch';dot.style.background=repeaterColor(key);
  const label=document.createElement('span');label.textContent=displayName(r)+(missing?' · none here':'');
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
async function load({background=false}={}){
 const version=++requestVersion;loading=true;if(!background)$('status').textContent='Loading...';
 try{
  const sid=$('session').value,q=new URLSearchParams();if(sid)q.set('session',sid);
  q.set('period',$('coveragePeriod').value);
  const res=await fetch('/api/coverage?'+q.toString(),{cache:'no-store'});
  if(!res.ok)throw Error('Coverage API returned HTTP '+res.status);
  const data=await res.json();if(version!==requestVersion)return false;
  allPoints=data.points;heard=data.heard_repeaters;
  for(const r of heard)known.set(r.public_key,r);
  // Chosen repeaters stay chosen, even if this period or drive has none of their receptions.
  renderSelected();if(!$('choices').hidden)renderChoices();
  $('status').textContent=data.shown+' receptions · '+heard.length+' heard repeaters'+(data.capped?' · newest only':'');
  const id=data.identification;
  $('coverageEvidenceSummary').textContent=data.shown+' receptions'+(id?' · '+(id.by_id+id.by_location)+' matched to a repeater':'')+(data.capped?' · showing the newest only':'');
  $('notice').textContent=data.directory_count?'Repeater matches are estimates. Gaps between dots are unknown, not proof of no coverage.':'No server repeater directory imported yet. Reception dots remain available; ask the server administrator to import the type-2 directory.';
  render();
  fitIfNeeded(sid);
  return true;
 }catch(err){if(version===requestVersion&&!background)$('status').textContent=err.message;return false}
 finally{if(version===requestVersion)loading=false}
}
// Move the map only on first load, or when the chosen drive is out of view.
function fitIfNeeded(sid){
 if(!allPoints.length)return;
 const view=map.getBounds();
 if(firstLoad||(sid&&!allPoints.some(p=>view.contains([p.lat,p.lon]))))
  map.fitBounds(L.latLngBounds(allPoints.map(p=>[p.lat,p.lon])).pad(.08),{maxZoom:15});
 firstLoad=false;
}
// The drive list is small, so check it every minute and fetch receptions only
// when a drive has been added or a repeater has been added, renamed or moved. An open popup is left alone until the next check.
const REFRESH_MS=60000;
let drivesSignature=null,directoryCursor=null;
async function fetchDirectoryCursor(){const r=await fetch('/api/repeaters/sync-status',{cache:'no-store'});if(!r.ok)throw Error('Directory status unavailable');return (await r.json()).cursor}
const signatureOf=drives=>drives.map(s=>s.id+':'+s.packets).join('|');
async function fetchDrives(){const r=await fetch('/api/sessions',{cache:'no-store'});if(!r.ok)throw Error('Sessions unavailable');return r.json()}
function showDrives(drives){
 const select=$('session'),current=select.value;
 while(select.options.length>1)select.remove(1);
 for(const s of drives)select.add(new Option(s.id+' ('+s.packets+' RX)',s.id));
 if(current&&!drives.some(s=>s.id===current))select.add(new Option(current,current));
 select.value=current;
}
async function refresh(){
 if(loading||document.hidden||$('mapView').hidden||document.querySelector('#map .leaflet-popup'))return;
 try{
  const [drives,cursor]=await Promise.all([fetchDrives(),fetchDirectoryCursor()]),signature=signatureOf(drives);
  if(loading||(signature===drivesSignature&&cursor===directoryCursor))return;
  if(await load({background:true})){showDrives(drives);drivesSignature=signature;directoryCursor=cursor}
 }catch{/* Offline or restarting: try again at the next check. */}
}
// Coverage confidence is an explicit, bounded hypothetical-site inspection.
// It never changes the existing reception dots or planner ranking.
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
      '<br>Separate recent drives: '+Number(cell.recent_distinct_d1_surveys||0)+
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
$('session').onchange=()=>load();
$('coveragePeriod').onchange=()=>load();
const closeChoices=()=>{$('choices').hidden=true;$('search').setAttribute('aria-expanded','false')};
$('repeaterChooser').addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('choices').hidden){e.preventDefault();$('search').focus();closeChoices()}});
$('search').oninput=renderChoices;$('search').onfocus=renderChoices;
document.addEventListener('click',e=>{if(!$('repeaterChooser').contains(e.target))closeChoices()});
$('clear').onclick=()=>{selected.clear();$('search').value='';closeChoices();$('limitNote').textContent='';renderSelected();render()};
$('overlap').onchange=drawReceptions;
map.on('moveend',()=>{
 const zoomed=map.getZoom()!==drawnZoom;
 if(zoomed||!drawnBounds?.contains(map.getBounds()))drawReceptions();
 if(zoomed)drawRepeaters();
});
(async()=>{
 try{const [drives,cursor]=await Promise.all([fetchDrives(),fetchDirectoryCursor().catch(()=>null)]);showDrives(drives);if(await load()){drivesSignature=signatureOf(drives);directoryCursor=cursor}}
 catch(e){$('status').textContent=e.message}
 setInterval(refresh,REFRESH_MS);
 document.addEventListener('visibilitychange',refresh);
})();
