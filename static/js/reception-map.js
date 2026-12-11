
'use strict';
const $=id=>document.getElementById(id);
const map=L.map('map',{preferCanvas:true}).setView([54.5,-2.5],6);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(map);
const heatLayer=L.layerGroup().addTo(map),dotLayer=L.layerGroup().addTo(map),overlapLayer=L.layerGroup().addTo(map),repeaterLayer=L.layerGroup().addTo(map);
const d3ConfidenceLayer=L.layerGroup().addTo(map);
const canvas=L.canvas({padding:.3});
let allPoints=[],heard=[],layerMode='heatmap',requestVersion=0,firstLoad=true;
const selected=new Set(),MAX_SELECTED=8;
const palette=['#00C98A','#38BDF8','#F59E0B','#A78BFA','#F472B6','#60A5FA','#FB923C','#EAB308'];
const color=r=>r>=-90?'#00E599':r>=-110?'#F59E0B':r>=-120?'#FB923C':'#EF4444';
function repeaterColor(key){const index=heard.findIndex(r=>r.public_key===key);return palette[(index<0?0:index)%palette.length]}
function opacity(rssi){return Math.max(.18,Math.min(.9,.18+(Math.max(-130,Math.min(-75,rssi))+130)/55*.72))}
function escapeHTML(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function cellSize(){const z=map.getZoom();return z>=15?.00045:z>=12?.001:z>=9?.004:.016}
function render(){
 heatLayer.clearLayers();dotLayer.clearLayers();overlapLayer.clearLayers();repeaterLayer.clearLayers();
 const points=allPoints.filter(p=>Number.isFinite(p.rssi)&&(!selected.size||selected.has(p.repeater_key)));
 const cellDeg=cellSize(),cells=new Map();
 for(const p of points){
  const key=Math.floor(p.lat/cellDeg)+','+Math.floor(p.lon/cellDeg);
  let c=cells.get(key);if(!c){c={lat:0,lon:0,sum:0,count:0,d1Count:0,otherCount:0,perRepeater:new Map()};cells.set(key,c)}
  c.lat+=p.lat;c.lon+=p.lon;c.sum+=p.rssi;c.count++;if(p.d1_tagged)c.d1Count++;else c.otherCount++;
  if(p.repeater_key){let x=c.perRepeater.get(p.repeater_key);if(!x){x={sum:0,count:0};c.perRepeater.set(p.repeater_key,x)}x.sum+=p.rssi;x.count++}
 }
 if(layerMode!=='dots'){
  for(const c of cells.values()){
   const lat=c.lat/c.count,lon=c.lon/c.count,avg=c.sum/c.count;
   if(!selected.size){
    L.circleMarker([lat,lon],{radius:Math.min(15,5+Math.log2(c.count+1)*2),color:'#101820',weight:1.5,fillColor:c.d1Count?color(avg):'#A78BFA',fillOpacity:.65,renderer:canvas})
     .bindPopup('Sampled cell: '+c.count+' receptions<br>D1-tagged GPS: '+c.d1Count+' · other: '+c.otherCount+'<br>Mean RSSI: '+avg.toFixed(1)+' dBm').addTo(heatLayer);
   }else{
    const entries=[...c.perRepeater.entries()];
    // Offset coloured markers around the measured centroid so overlapping repeaters remain distinguishable.
    entries.forEach(([key,x],i)=>{
     const ringRadius=entries.length>1?Math.max(4,18-i*2):Math.min(18,6+Math.log2(x.count+1)*2);
     const marker=L.circleMarker([lat,lon],{radius:ringRadius,color:'#101820',weight:2,fillColor:repeaterColor(key),fillOpacity:opacity(x.sum/x.count),renderer:canvas});
     marker.bindPopup(escapeHTML(heard.find(r=>r.public_key===key)?.name||key.slice(0,8))+'<br>Sampled cell: '+x.count+' receptions<br>Mean RSSI: '+(x.sum/x.count).toFixed(1)+' dBm');
     marker.addTo(heatLayer);
    });
   }
  }
 }
 if(layerMode!=='heatmap'){
  for(const p of points){
   const tint=!p.d1_tagged?'#A78BFA':selected.size?repeaterColor(p.repeater_key):color(p.rssi);
   L.circleMarker([p.lat,p.lon],{radius:3,color:'#101820',fillColor:tint,fillOpacity:selected.size?opacity(p.rssi):.8,weight:1.25,renderer:canvas})
    .bindPopup('RSSI: '+p.rssi+' dBm<br>SNR: '+(p.snr??'--')+' dB<br>Survey: '+(p.d1_tagged?'D1-tagged GPS':'Other / legacy')+'<br>Evidence: '+escapeHTML(p.evidence)+'<br>Hash width: '+(p.hash_width??'--')+' bytes<br>Time: '+escapeHTML(p.ts||'--')).addTo(dotLayer);
  }
 }
 let overlaps=0;
 if(selected.size>1){
  for(const c of cells.values()){
   if(c.perRepeater.size<2)continue;
   overlaps++;
   if($('overlap').checked){
    const lat=c.lat/c.count,lon=c.lon/c.count;
    const names=[...c.perRepeater.keys()].map(key=>heard.find(r=>r.public_key===key)?.name||key.slice(0,8));
    L.circleMarker([lat,lon],{radius:21,color:'#A78BFA',weight:3,fill:false,dashArray:'5 4',renderer:canvas})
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
  const label=document.createElement('span');label.textContent=r.name;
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
  const name=document.createElement('span');name.textContent=(selected.has(r.public_key)?'✓ ':'')+r.name;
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
  $('coverageEvidenceSummary').textContent=f?f.d1_tagged_gps_receptions+' D1-tagged GPS receptions · '+f.other_receptions+' other / legacy'+(f.limited?' · display capped':''):'Evidence summary unavailable';
  $('notice').textContent=data.directory_count?'D1-tagged GPS evidence is not necessarily C3 ranking input. Likely last-hop is estimated. Sampled cells do not imply continuous coverage.':'No server repeater directory imported yet. General reception heatmap remains available; ask the server administrator to import the type-2 directory.';
   render();
   // Planner context is independently loaded; do not couple it to map filters.
   if(firstLoad&&allPoints.length){map.fitBounds(L.latLngBounds(allPoints.map(p=>[p.lat,p.lon])).pad(.08));firstLoad=false}
 }catch(err){if(version===requestVersion)$('status').textContent=err.message}
}
// D3 confidence is an explicit, bounded hypothetical-site inspection.
// It never changes the existing reception heatmap or C3 recommendation ranking.
let d3Run=0;
const d3Colors={observed_and_modelled:'#00E599',observed_only:'#38BDF8',
                modelled_only:'#60A5FA',insufficient_evidence:'#64748B'};
$('d3Assess').onclick=async()=>{
 const height=Number($('d3Height').value),centre=map.getCenter();
 if(!Number.isFinite(height)||height<1||height>30){$('d3ConfidenceMessage').textContent='Enter a height from 1 to 30 m.';return}
 if(map.getZoom()<10){$('d3ConfidenceMessage').textContent='Zoom in to at least level 10 before assessing a local area.';return}
 const v=++d3Run;d3ConfidenceLayer.clearLayers();$('d3Assess').disabled=true;
 $('d3ConfidenceMessage').textContent='Assessing hypothetical RF coverage and stored packet evidence…';
 const dLat=5/111.195,dLon=5/(111.195*Math.max(.2,Math.cos(centre.lat*Math.PI/180)));
 const area={south:centre.lat-dLat,north:centre.lat+dLat,west:centre.lng-dLon,east:centre.lng+dLon};
 const radio={transmit_power_dbm:22,transmit_antenna_gain_dbi:3,receive_antenna_gain_dbi:3,
              transmit_system_loss_db:.5,receive_system_loss_db:.5,receiver_sensitivity_dbm:-125};
 const payload={boundary:area,cell_size_m:1000,max_cells:200,max_path_evaluations:400,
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
   L.geoJSON({type:'Feature',geometry:cell.geometry,properties:{}},{style:{color,weight:1,fillColor:color,fillOpacity:.25},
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
$('d3Visible').onchange=()=>{if($('d3Visible').checked)map.addLayer(d3ConfidenceLayer);else map.removeLayer(d3ConfidenceLayer)};
$('d3Clear').onclick=()=>{++d3Run;d3ConfidenceLayer.clearLayers();$('d3Assess').disabled=false;$('d3ConfidenceMessage').textContent='Confidence cells cleared.'};
$('session').onchange=()=>{firstLoad=true;load()};
$('coveragePeriod').onchange=()=>{firstLoad=true;load()};
$('showOtherEvidence').onchange=()=>{firstLoad=true;load()};
$('search').oninput=renderChoices;$('search').onfocus=renderChoices;
document.addEventListener('click',e=>{if(!$('repeaterChooser').contains(e.target)){$('choices').hidden=true;$('search').setAttribute('aria-expanded','false')}});
$('clear').onclick=()=>{selected.clear();$('search').value='';$('choices').hidden=true;$('limitNote').textContent='';renderSelected();render()};
$('overlap').onchange=render;
document.querySelectorAll('[data-layer]').forEach(b=>b.onclick=()=>{layerMode=b.dataset.layer;document.querySelectorAll('[data-layer]').forEach(x=>x.classList.toggle('active',x===b));render()});
map.on('zoomend',render);
(async()=>{try{const r=await fetch('/api/sessions');if(!r.ok)throw Error('Sessions unavailable');const sessions=await r.json();for(const s of sessions)$('session').add(new Option(s.id+' ('+s.packets+' RX)',s.id));await load()}catch(e){$('status').textContent=e.message}})();
