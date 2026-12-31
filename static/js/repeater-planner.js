
// Display-only diagnostic policy; API identifiers and RF states remain unchanged.
function meshcoreRfStatusLabel(code) {
 const labels = {
  native_terrain_missing: 'Terrain data unavailable',
  terrain_unavailable: 'Terrain data unavailable',
  native_rf_busy: 'RF engine temporarily busy',
  native_path_invalid: 'Path could not be assessed',
  native_profile_invalid: 'Terrain profile unavailable',
  work_budget_exhausted: 'stopped at the calculation limit',
  terrain_work_budget_exhausted: 'stopped at the calculation limit',
  deadline_exhausted: 'Assessment time limit reached',
  path_evaluation_limit: 'Path evaluation limit reached',
  crc_profile_unavailable: 'some signal paths could not be calculated',
  crc_profile_outside_supported_range: 'some repeaters are too close or too far to calculate',
  unassessed: 'Not assessed',
  unknown: 'Unknown',
  not_reached: 'Computation limit not reached'
 };
 return typeof code === 'string' && code ? (Object.hasOwn(labels, code) ? labels[code] : code) : 'Unknown';
}
function meshcoreRfAssessmentNotice(result) {
 const codes = new Set();
 const limit = result?.computation_limits?.status;
 if (limit && limit !== 'not_reached') codes.add(limit);
 const counts = result?.per_reason_diagnostic_counts;
 for (const group of [counts?.assessment, counts?.screening?.unknown, counts?.screening?.unassessed]) {
  for (const [code, count] of Object.entries(group || {})) {
   if (Number.isFinite(count) && count > 0) codes.add(code);
  }
 }
 return [...new Set([...codes].map(meshcoreRfStatusLabel))].join('; ');
}

(()=>{
 'use strict';
 const $=id=>document.getElementById(id);
 const labMap=L.map('labMap',{preferCanvas:true}).setView([54.5,-2.5],6);
 window.meshcorePlannerMap = labMap;terrainArea.limit(labMap);
 L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(labMap);
 const areaLayer=L.layerGroup().addTo(labMap),pins=L.layerGroup().addTo(labMap),coverage=L.layerGroup().addTo(labMap);
  for(const id of ['plannerToolbar','plannerLayers','mapLegend','plannerStatus']){L.DomEvent.disableClickPropagation($(id));L.DomEvent.disableScrollPropagation($(id));}
  const existingRepeatersLayer=L.layerGroup().addTo(labMap),connectionPathsLayer=L.layerGroup().addTo(labMap);
  const compareExistingLayer=L.layerGroup().addTo(labMap),compareOverlapLayer=L.layerGroup().addTo(labMap),compareUnknownLayer=L.layerGroup().addTo(labMap),compareWardriveLayer=L.layerGroup().addTo(labMap);
  const evidenceSelected=new Set();let networkReport=null;let compareOverride=false;
  const compareSelected=new Set();const MAX_COMPARE_SELECTED=8;
  let lastCoverageResult=null,coverageVersion=0;
 let directoryRepeaters=[],directoryLoaded=false,directoryCursor=null;
  const siteMarkers=new Map();
  // Driven squares sit under the pins and links.
  const drivenLayer=L.layerGroup().addTo(labMap),redriveLayer=L.layerGroup().addTo(labMap);
  let picture=null,pictureRun=0,signalReport=null;
  let lastBackhaul=null;
 let bounds=null,draw=false,first=null,runId=0,inspectionId=0,selectedSite=null,running=false;
 function status(message,error=false){$('plannerStatus').hidden=false;$('plannerStatus').textContent=message;$('plannerStatus').style.color=error?'#EF4444':''}
 function note(message,error=false){$('c3PlannerMessage').textContent=message;$('c3PlannerMessage').dataset.state=error?'error':'ok'}
 function inspectionNote(message,error=false){$('siteAssessmentMessage').textContent=message;$('siteAssessmentMessage').dataset.state=error?'error':'ok'}
 function num(id){const node=$(id);if(!node.checkValidity()||node.value.trim()==='')throw Error('Invalid or missing '+id);const n=Number(node.value);if(!Number.isFinite(n))throw Error('Invalid '+id);return n}
 function setBounds(s,w,n,e){
  if(![s,w,n,e].every(Number.isFinite)||s>=n||w>=e||s < -90||n > 90||w < -180||e > 180)throw Error('Invalid planning bounds');
  if(!terrainArea.contains([(s+n)/2,(w+e)/2]))throw Error('The middle of this area is outside your terrain data');
  bounds={south:s,west:w,north:n,east:e};
  for(const [id,v] of [['areaSouth',s],['areaWest',w],['areaNorth',n],['areaEast',e]])$(id).value=v.toFixed(6);
  areaLayer.clearLayers();L.rectangle([[s,w],[n,e]],{color:'#F59E0B',weight:2,dashArray:'6 4',fillOpacity:.04}).addTo(areaLayer);
  labMap.fitBounds([[s,w],[n,e]],{padding:[20,20],maxZoom:13});$('planButton').disabled=false;status('Area selected. Review radio settings, then find locations.');
 }
  function clearPicture(){++pictureRun;picture?.layer?.remove();picture?.legend?.remove();picture=null;$('plannerPictureNote').textContent=''}
  // The same coverage picture as Site Assessment, for the chosen recommendation.
  async function showPicture(site){
   clearPicture();if(!$('showSiteCoverage').checked||!site.squares_fixed)return;
   const run=pictureRun;$('plannerPictureNote').textContent='Drawing the coverage picture…';
   try{
    const body=JSON.stringify({lat:site.lat,lon:site.lon,height:site.height_m,gain:num('candidateGain')});
    let response,data;
    for(let attempt=0;attempt<4;attempt++){
     response=await fetch('/api/lab/site-heatmap',{method:'POST',headers:{'Content-Type':'application/json'},body});
     data=await response.json();if(run!==pictureRun)return;
     if(response.status!==429&&response.status!==503)break;
     await new Promise(done=>setTimeout(done,1500));if(run!==pictureRun)return;
    }
    if(!response.ok)throw Error(data.detail||data.error||'HTTP '+response.status);
    const real=siteHeatmap.reduced(data,siteHeatmap.decode(data),signalReport.extra_loss_db,signalReport.good_dbm),area=siteHeatmap.summary(real.data,real.grid);
    picture={layer:siteHeatmap.overlay(labMap,real.data,real.grid),legend:siteHeatmap.legend(true,area.missing_share>.01,'Good signal').addTo(labMap)};
    $('plannerPictureNote').textContent='Site #'+site.rank+': '+'good signal is likely inside the line, about '+Math.round(area.inside_km2).toLocaleString()+' km². Weaker colours beyond it may still work.';
   }catch(error){if(run===pictureRun)$('plannerPictureNote').textContent='No coverage picture: '+error.message}
  }
  const SQUARE_STYLE={good:'#16A34A',weak:'#DC2626',silent:'#7C3AED',likely:'#0284C7'};
  function drawDriven(){
   drivenLayer.clearLayers();if(!signalReport||!$('showDrivenSquares').checked)return;
   for(const q of signalReport.squares){
    const [s,w,n,e]=q.bounds,tint=SQUARE_STYLE[q.state],by=q.fixed_by?'<br>Site #'+Number(q.fixed_by)+' should give good signal here.':'';
    L.rectangle([[s,w],[n,e]],{color:tint,weight:q.fixed_by||q.state==='likely'?2:1,opacity:q.state==='good'?.45:.95,fillColor:tint,fillOpacity:q.state==='good'?.08:.28})
     .bindPopup((q.state==='likely'?'Weak when last driven, but '+escapeHTML(q.likely_from||'a newer repeater')+' has arrived since and probably covers it. Drive it again to check.':q.state==='silent'?'Driven, but nothing heard':q.state==='weak'?'Weak: best repeater '+Number(q.signal_dbm)+' dBm':'Good: best repeater '+Number(q.signal_dbm)+' dBm')+'<br>Driven on '+Number(q.days)+' day'+(q.days===1?'':'s')+by).addTo(drivenLayer);
   }
  }
  function showRedrive(stretches){
   const rows=$('plannerRedriveRows');rows.replaceChildren();redriveLayer.clearLayers();
   $('plannerRedrive').hidden=!stretches.length;
   stretches.forEach((stretch,index)=>{
    const places=stretch.places.map(([s,w,n,e])=>L.latLngBounds([s,w],[n,e])),count=Number(stretch.squares);
    const row=document.createElement('button');row.type='button';row.className='redrive-row';row.setAttribute('aria-pressed','false');
    const title=document.createElement('strong');title.textContent=String.fromCharCode(65+index)+' · '+count+' weak square'+(count===1?'':'s');
    const detail=document.createElement('small');detail.textContent=Number(stretch.lat).toFixed(5)+', '+Number(stretch.lon).toFixed(5)+' · about '+Math.round(stretch.expected_good/count*20)*5+'% chance'+(count===1?'':' each')+' of good signal now';
    row.append(title,detail);
    if(stretch.likely){const why=document.createElement('small');why.textContent=stretch.likely+' probably covered now by '+(stretch.newer_repeaters.join(', ')||'a newer repeater');row.append(why)}
    row.onclick=()=>{
     redriveLayer.clearLayers();
     for(const place of places)L.rectangle(place,{color:'#0F172A',weight:4,fill:false,interactive:false}).addTo(redriveLayer);
     labMap.fitBounds(places.reduce((all,place)=>all.extend(place),L.latLngBounds(places[0].getSouthWest(),places[0].getNorthEast())).pad(.3),{maxZoom:14});
     rows.querySelectorAll('.redrive-row').forEach(x=>x.setAttribute('aria-pressed',String(x===row)));
    };
    rows.append(row);
   });
  }
  function clearResults(){showRedrive([]);clearPicture();signalReport=null;drivenLayer.clearLayers();$('plannerTechnicalSummary').textContent='';++runId;++inspectionId;++coverageVersion;selectedSite=null;lastBackhaul=null;lastCoverageResult=null;if(networkReport)compareSelected.clear();networkReport=null;evidenceSelected.clear();compareOverride=false;renderCompareRepeaterList();siteMarkers.clear();pins.clearLayers();coverage.clearLayers();connectionPathsLayer.clearLayers();compareExistingLayer.clearLayers();compareOverlapLayer.clearLayers();compareUnknownLayer.clearLayers();compareWardriveLayer.clearLayers();$('c3PlannerSites').replaceChildren();$('siteBackhaulResults').replaceChildren();$('siteBackhaulMessage').textContent='Select a numbered recommendation to assess paths to existing repeaters.';inspectionNote('Select a recommendation to inspect its 1 km RF cells.');$('compareStatus').textContent='Select a candidate to assess the selected network scenario.';for(const id of ['compareExistingArea','compareProposedArea','compareOverlapArea','compareAdditionalArea','compareImprovementArea'])$(id).textContent='—';note('Select an area and choose Find best locations.');}
 $('drawArea').onclick=()=>{draw=!draw;first=null;$('drawArea').classList.toggle('active',draw);status(draw?'Click two opposite corners on the map.':'Area selection cancelled.');};
 labMap.on('click',e=>{if(!draw)return;if(!terrainArea.contains(e.latlng)){status(terrainArea.NO_TERRAIN,true);return;}if(!first){first=e.latlng;status('Click the opposite corner.');return;}try{setBounds(Math.min(first.lat,e.latlng.lat),Math.min(first.lng,e.latlng.lng),Math.max(first.lat,e.latlng.lat),Math.max(first.lng,e.latlng.lng));clearResults();}catch(err){status(err.message,true)}finally{draw=false;first=null;$('drawArea').classList.remove('active')}});
 $('applyBounds').onclick=()=>{try{setBounds(num('areaSouth'),num('areaWest'),num('areaNorth'),num('areaEast'));clearResults()}catch(err){status(err.message,true)}};
  $('clearArea').onclick=()=>{compareSelected.clear();renderCompareRepeaterList();draw=false;first=null;bounds=null;running=false;$('drawArea').classList.remove('active');areaLayer.clearLayers();clearResults();$('planButton').disabled=true;for(const id of ['areaSouth','areaWest','areaNorth','areaEast'])$(id).value='';status('Area cleared.');};
 const UK_RADIO=Object.freeze({frequency_mhz:869.618,tx_dbm:22,loss_db:0.5,sensitivity_dbm:-125,receiver_height_m:2,receiver_gain_dbi:3,existing_height_m:10,existing_gain_dbi:3,search_radius_km:35});
 function radio(gain){return {transmit_power_dbm:UK_RADIO.tx_dbm,transmit_antenna_gain_dbi:gain,receive_antenna_gain_dbi:gain,transmit_system_loss_db:UK_RADIO.loss_db,receive_system_loss_db:UK_RADIO.loss_db,receiver_sensitivity_dbm:UK_RADIO.sensitivity_dbm}}
 function buildAssessment(area,coordinates,height){const gain=num('candidateGain');return {
   boundary:area,cell_size_m:1000,active_repeater_ids:null,
   proposed_repeater:{coordinates,antenna_height_m:height,radio_profile:radio(gain)},
   receiver_antenna_height_m:UK_RADIO.receiver_height_m,
   receiver_radio_profile:radio(UK_RADIO.receiver_gain_dbi),
   radio_frequency_mhz:UK_RADIO.frequency_mhz,fresnel_clearance_fraction:0.6,required_link_margin_db:0,direction:'bidirectional'
 };}
 function planning(area){return {area,candidate_height_m:num('maxCandidateHeight'),existing_height_m:UK_RADIO.existing_height_m,max_radius_km:UK_RADIO.search_radius_km,recommendation_count:5,grid_size:11,radio_frequency_mhz:UK_RADIO.frequency_mhz,fresnel_clearance_fraction:0.6};}
 function km2(n){return Number.isFinite(n)?(n/1e6).toFixed(2)+' km²':'unresolved'}
 // Contextual reception near candidate coordinates, NOT candidate RF proof.
 function d4ContextText(site){
  const c=site.reception_context;
  if(!c||c.evidence_quality==='unavailable')return 'nearby reception context unavailable';
  const labels={
   repeated_recent_reception:'repeated recent nearby receiver receptions',
   limited_recent_survey_evidence:'limited recent nearby receiver receptions',
   recent_legacy_or_unidentified_survey:'recent nearby receiver receptions',
   historical_reception_only:'historical nearby receiver receptions',
   no_spatially_qualified_reception:'no GPS-qualified reception in supplied scan (unknown)'
  };
  return (labels[c.evidence_quality]||'nearby reception evidence unknown')+
   ' · '+(Number(c.recent_packet_count)||0)+' recent packets · '+
   (Number(c.recent_distinct_d1_surveys)||0)+' separate drives · NOT proposed-site RF proof';
 }
 function inspectionBounds(site){
  // A 20 km by 20 km footprint fits the RF engine's 1000-cell cap at 1 km.
  const dLat=10/111.195,dLon=10/(111.195*Math.max(0.2,Math.cos(site.lat*Math.PI/180)));
  const south=Math.max(bounds.south,site.lat-dLat),north=Math.min(bounds.north,site.lat+dLat);
  const west=Math.max(bounds.west,site.lon-dLon),east=Math.min(bounds.east,site.lon+dLon);
  return {south,west,north,east};
 }
 function distanceKm(a,b,c,d){const rad=Math.PI/180,dl=(c-a)*rad,do_=(d-b)*rad,x=Math.sin(dl/2)**2+Math.cos(a*rad)*Math.cos(c*rad)*Math.sin(do_/2)**2;return 6371*2*Math.atan2(Math.sqrt(x),Math.sqrt(1-x))}
  // Coverage crossover: directory positions are assumed, not verified active nodes.
  function compareNearby(){
    const centre=selectedSite|| (bounds?{lat:(bounds.south+bounds.north)/2,lon:(bounds.west+bounds.east)/2}:{lat:labMap.getCenter().lat,lon:labMap.getCenter().lng});
    return directoryRepeaters.filter(r=>/^[0-9a-f]{64}$/.test(r.public_key||'')&&Number.isFinite(r.lat)&&Number.isFinite(r.lon))
      .map(r=>({...r,compareDistance:distanceKm(centre.lat,centre.lon,r.lat,r.lon)}))
      .sort((a,b)=>a.compareDistance-b.compareDistance||a.public_key.localeCompare(b.public_key));
  }
  function renderCompareRepeaterList(){
    const list=$('compareRepeaterList');list.replaceChildren();
    if(!directoryLoaded){list.textContent='Repeater directory not loaded.';return}
    const query=$('compareRepeaterSearch').value.trim().toLowerCase();
    const ordered=compareNearby();
    const matches=(query?ordered.filter(r=>(r.name||'').toLowerCase().includes(query)||r.public_key.includes(query)):ordered.filter(r=>r.compareDistance<=UK_RADIO.search_radius_km));
    const visible=[...ordered.filter(r=>compareSelected.has(r.public_key)),...matches.filter(r=>!compareSelected.has(r.public_key))].slice(0,30);
    for(const r of visible){
      const row=document.createElement('label');row.className='compare-repeater';
      const check=document.createElement('input');check.type='checkbox';check.checked=compareSelected.has(r.public_key);check.setAttribute('aria-label','Assume active: '+(r.name||r.public_key.slice(0,12)));
      const info=document.createElement('span'),title=document.createElement('strong'),detail=document.createElement('small');
      title.textContent=r.name||'Unnamed repeater';detail.textContent=r.compareDistance.toFixed(1)+' km · '+(evidenceSelected.has(r.public_key)?'recent repeated probabilistic reception; onward connectivity unverified':'listed position')+' · '+r.public_key.slice(0,12);
      info.append(title,detail);row.append(check,info);list.append(row);
      check.addEventListener('change',()=>{
        if(check.checked&&compareSelected.size>=MAX_COMPARE_SELECTED){check.checked=false;$('compareSelectionStatus').textContent='Limit: eight assumed-active repeaters.';return}
        compareOverride=true;if(check.checked)compareSelected.add(r.public_key);else compareSelected.delete(r.public_key);
        refreshCompareSelection();
      });
    }
    if(!visible.length)list.textContent=query?'No matching repeaters.':'No nearby repeaters within 35 km. Search the directory by name.';
    $('compareSelectionStatus').textContent=compareSelected.size+' / '+MAX_COMPARE_SELECTED+' existing repeaters selected. '+(networkReport?(compareOverride?'Manual scenario override; not the ranked network scenario.':compareSelected.size?'Automatically selected from recent repeated reception evidence; onward connectivity unverified.':'No qualifying evidence-backed repeaters; existing coverage unknown.'):'Manual assumed-active scenario.')+(matches.length>visible.length?' Showing first 30 matches.':'');
  }
  function refreshCompareSelection(){
    renderCompareRepeaterList();
    if(selectedSite)inspect(selectedSite)
  }
  $('compareRepeaterSearch').addEventListener('input',renderCompareRepeaterList);
  $('compareNearest').addEventListener('click',()=>{
    compareOverride=true;compareSelected.clear();
    for(const r of compareNearby().filter(r=>r.compareDistance<=UK_RADIO.search_radius_km).slice(0,3))compareSelected.add(r.public_key);
    refreshCompareSelection();
  });
  $('compareClear').addEventListener('click',()=>{compareOverride=true;compareSelected.clear();refreshCompareSelection()});
  $('compareEvidence').addEventListener('click',()=>{compareOverride=false;compareSelected.clear();for(const id of evidenceSelected)compareSelected.add(id);refreshCompareSelection()});
  $('compareScope').addEventListener('change',()=>{if(selectedSite)inspect(selectedSite)});
  function compareBoundary(site){
    if($('compareScope').value!=='area')return {area:inspectionBounds(site),cellSize:1000};
    if(!bounds)throw Error('Select a planning area first.');
    if(networkReport?.weak_reception_grid_m)return {area:{...bounds},cellSize:networkReport.weak_reception_grid_m};
    const latKm=(bounds.north-bounds.south)*111.195;
    const lonKm=(bounds.east-bounds.west)*111.195*Math.max(.2,Math.cos((bounds.north+bounds.south)*Math.PI/360));
    for(const cellSize of [1000,2000,3000,5000,10000]){
      const n=(Math.ceil(latKm*1000/cellSize)+2)*(Math.ceil(lonKm*1000/cellSize)+2);
      if(n<=850)return {area:{...bounds},cellSize};
    }
    throw Error('Planning boundary too large for a 1,000-cell comparison. Select a smaller area.');
  }
  function clearCompareLayers(){
    coverage.clearLayers();compareExistingLayer.clearLayers();compareOverlapLayer.clearLayers();compareUnknownLayer.clearLayers();
  }
  function compareClassify(cell){
    const weak=cell.weak_reception===true;
    const uncertain=cell.coverage_uncertain===true;
    const e=cell.existing_state,p=cell.proposed_local_state;
    const delta=cell.predicted_margin_improvement_db;
    const stateLabel=state=>({pass:'modelled coverage',fail:'insufficient coverage',unknown:'unknown coverage',unassessed:'not assessed'})[state]||'unknown coverage';
    if(e==='pass'&&p==='pass'&&Number.isFinite(delta)&&delta>=3)return {kind:'proposed',improved:true,unresolved:uncertain,label:delta>=20?'Excellent improvement':delta>=10?'Good improvement':'Moderate improvement'};
    if(e==='pass'&&p==='pass'&&weak&&!Number.isFinite(delta))return {kind:'proposed',improved:true,unresolved:true,label:'Potential improvement'};
    if(e==='pass'&&p==='pass'&&uncertain)return {kind:'overlap',unresolved:true,label:'Little or no improvement — uncertain'};
    if(e==='pass'&&p==='pass')return {kind:'overlap',label:'Little or no improvement'};
    if(e==='pass')return {kind:'existing',label:p==='fail'?'Existing only (proposed fail)':'Existing pass; proposed '+stateLabel(p),unresolved:p!=='fail'};
    if(p==='pass'&&e==='fail')return {kind:'proposed',label:'New coverage'};
    if(p==='pass')return {kind:'proposed',unresolved:true,label:'Proposed pass; existing '+stateLabel(e)+' (additional area unresolved)'};
    if(e==='fail'&&p==='fail')return {kind:'none',label:'No predicted coverage'};
    return {kind:'unknown',unresolved:true,label:'Unresolved (existing '+stateLabel(e)+', proposed '+stateLabel(p)+')'};
  }
  function updateCompareVisibility(){
    for(const [layer,id] of [[compareExistingLayer,'compareShowExisting'],[coverage,'compareShowProposed'],[compareOverlapLayer,'compareShowOverlap'],[compareUnknownLayer,'compareShowUnknown']]){
      if($('showSiteCoverage').checked&&$(id).checked)layer.addTo(labMap);else labMap.removeLayer(layer);
    }
    if($('compareShowWardrive').checked)compareWardriveLayer.addTo(labMap);else labMap.removeLayer(compareWardriveLayer);
  }
  function drawCompareCoverage(result){
    clearCompareLayers();let drawn=0;
    if(!compareSelected.size){
      // Preserve the established proposed-only inspection when the existing scenario is unspecified.
      for(const cell of result.cells||[]){
        if(cell.proposed_local_state!=='pass'||!cell.geometry)continue;
        L.geoJSON({type:'Feature',geometry:cell.geometry,properties:{}},{style:{color:'#475569',dashArray:'4 4',weight:2,fillColor:'#64748B',fillOpacity:.45},onEachFeature:(_,shape)=>shape.bindPopup('Proposed RF pass · '+km2(cell.area_m2)+' · existing coverage unknown; not additional coverage')}).addTo(coverage);drawn++;
      }
    }else{
      const styles={existing:['#2563EB',compareExistingLayer],proposed:['#008F55',coverage],overlap:['#9333EA',compareOverlapLayer],unknown:['#64748B',compareUnknownLayer]};
      for(const cell of result.cells||[]){
        if(!cell.geometry)continue;
        const sameGrid=$('compareScope').value==='area'&&networkReport?.weak_reception_grid_m===result.grid?.cell_size_m&&Math.abs((networkReport?.weak_reception_grid_center?.lat??Infinity)-result.grid?.projection_center?.lat)<1e-8&&Math.abs((networkReport?.weak_reception_grid_center?.lon??Infinity)-result.grid?.projection_center?.lon)<1e-8;
        const weak=!compareOverride&&sameGrid&&networkReport?.weak_reception_cells?.some(id=>JSON.stringify(id)===JSON.stringify(cell.cell_id));
        const uncertain=!compareOverride&&networkReport?.coverage_confidence==='uncalibrated_or_partial';
        const classification=compareClassify({...cell,weak_reception:!!weak,coverage_uncertain:!!uncertain});if(classification.kind==='none')continue;
        const [baseColor,layer]=styles[classification.kind];
        const color=classification.improved?'#EAB308':classification.kind==='proposed'&&cell.existing_state!=='fail'?'#64748B':baseColor;
        L.geoJSON({type:'Feature',geometry:cell.geometry,properties:{}},{style:{color:classification.unresolved?'#475569':color,weight:2,dashArray:classification.unresolved?'4 4':undefined,fillColor:color,fillOpacity:classification.kind==='unknown'?.40:.55},onEachFeature:(_,shape)=>{
          const popup=document.createElement('div');const head=document.createElement('strong');head.textContent=classification.label;
          const detail=document.createElement('p');detail.textContent=classification.unresolved?'Prediction uncertain; field checks needed.':'Predicted only; not field verified.';
          popup.append(head,detail);
          const technical=document.createElement('details');const summary=document.createElement('summary');summary.textContent='Technical details';technical.append(summary);popup.append(technical);
          for(const [label,value] of [['Best existing margin',cell.existing_best_link_margin_db],['Proposed margin',cell.proposed_minimum_link_margin_db],['Predicted margin change',cell.predicted_margin_improvement_db]]){
            if(Number.isFinite(value)){const line=document.createElement('p');line.textContent=label+': '+value.toFixed(1)+' dB';technical.append(line);}
          }
          shape.bindPopup(popup,{maxWidth:250,minWidth:140,maxHeight:160,autoPanPaddingTopLeft:[12,85],autoPanPaddingBottomRight:[12,20]});
        }}).addTo(layer);drawn++;
      }
    }
    const area=id=>$(id).textContent='—';
    if(compareSelected.size){
      for(const [id,key] of [['compareExistingArea','existing_scenario_pass_area_m2'],['compareProposedArea','proposed_local_pass_area_m2'],['compareOverlapArea','existing_proposed_overlap_area_m2'],['compareAdditionalArea','definite_modelled_additional_local_area_m2'],['compareImprovementArea','signal_improvement_overlap_area_m2']]){
        $(id).textContent=Number.isFinite(result[key])?km2(result[key]):'—';
      }
    }else{
      for(const id of ['compareExistingArea','compareOverlapArea','compareAdditionalArea','compareImprovementArea'])area(id);
      $('compareProposedArea').textContent=Number.isFinite(result.proposed_local_pass_area_m2)?km2(result.proposed_local_pass_area_m2):'—';
    }
    const partial=result.status!=='available'||(result.computation_limits?.status&&result.computation_limits.status!=='not_reached');
    $('compareStatus').textContent=(partial?'PARTIAL assessment — unresolved cells are not failures. ':'')+
      (meshcoreRfAssessmentNotice(result)?meshcoreRfAssessmentNotice(result)+'. ':'')+
      (compareSelected.size?compareSelected.size+' existing repeaters ('+(networkReport&&!compareOverride?'evidence-selected':'manual assumption')+'). ':'Existing-network scenario unknown; no additional/overlap claim. ')+
      (networkReport&&!compareOverride?'RSSI excess-loss estimates: '+Object.values(networkReport.coverage_calibration||{}).filter(c=>c.status==='estimated').length+' repeater(s); others use assumed profiles. ':'')+drawn+' assessed geometries rendered · '+result.cell_count+' cells · '+result.grid?.cell_size_m+' m grid. All results are conditional RF predictions.';
    inspectionNote(compareSelected.size?drawn+' modelled comparison cells displayed. Existing, proposed and crossover are conditional; backhaul and actual reception unverified.':drawn+' '+(result.grid?.cell_size_m===1000?'local 1 km RF pass cells displayed (up to 10 km from site).':'modelled RF pass cells displayed within the assessed boundary.')+' Existing coverage unknown; backhaul and actual reception unverified.');
    updateCompareVisibility();
  }
  // The Coverage Map's period filter is display-only.
  // Keep the planner's contextual WarDriven overlay on an independent lifetime
  // sample. Neither overlay is the actual ranking input selection.
  let plannerWardrivePoints=[],plannerWardriveLoaded=false,plannerWardriveLoading=false;
  async function loadPlannerWardriveEvidence(){
    if(plannerWardriveLoaded||plannerWardriveLoading)return;
    plannerWardriveLoading=true;
    try{
      const response=await fetch('/api/coverage?period=all',{cache:'no-store'});
      if(!response.ok)throw Error('HTTP '+response.status);
      const data=await response.json();
      plannerWardrivePoints=Array.isArray(data.points)?data.points:[];
      plannerWardriveLoaded=true;
      drawCompareWardrive();
    }catch(error){
      $('compareStatus').textContent='WarDriven context unavailable: '+error.message;
    }finally{plannerWardriveLoading=false}
  }
  function drawCompareWardrive(){
    compareWardriveLayer.clearLayers();
    if(!$('compareShowWardrive').checked||!bounds)return;
    // Reuse the bounded reception API sample; do not interpret unsampled areas as failures.
    if(!plannerWardriveLoaded){void loadPlannerWardriveEvidence();return;}
    const source=plannerWardrivePoints;
    const inside=source.filter(p=>Number.isFinite(p.lat)&&Number.isFinite(p.lon)&&p.lat>=bounds.south&&p.lat<=bounds.north&&p.lon>=bounds.west&&p.lon<=bounds.east);
    const step=Math.max(1,Math.ceil(inside.length/1500));
    for(let i=0;i<inside.length;i+=step){
      const p=inside[i];const tint=Number.isFinite(p.rssi)?color(p.rssi):'#64748B';
      L.circleMarker([p.lat,p.lon],{radius:3,color:tint,fillColor:tint,fillOpacity:.8,weight:0,interactive:true})
        .bindPopup('WarDriven receiver observation · RSSI '+escapeHTML(p.rssi??'unknown')+' dBm · SNR '+escapeHTML(p.snr??'unknown')+' dB · '+escapeHTML(p.evidence||'unknown')+' · not proof of repeater coverage').addTo(compareWardriveLayer);
    }
    $('compareStatus').textContent=($('compareStatus').textContent||'')+' · '+Math.ceil(inside.length/step)+' WarDriven points shown (source may be capped; missing points are unknown).';
  }
  window.meshcoreRefreshPlannerEvidence=drawCompareWardrive;
  renderCompareRepeaterList();
  for(const id of ['compareShowExisting','compareShowProposed','compareShowOverlap','compareShowUnknown'])$(id).addEventListener('change',updateCompareVisibility);
  $('compareShowWardrive').addEventListener('change',()=>{updateCompareVisibility();drawCompareWardrive()});

  async function fetchDirectoryCursor(){const r=await fetch('/api/repeaters/sync-status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);return (await r.json()).cursor}
  async function loadPlannerDirectory(force=false){
  if(directoryLoaded&&!force)return;
  try{
   const cursor=await fetchDirectoryCursor();
   const r=await fetch('/api/lab/coverage-assessment/repeaters',{cache:'no-store'});
   const data=await r.json();if(!r.ok)throw Error(data.detail||data.error||'HTTP '+r.status);
   directoryRepeaters=Array.isArray(data.repeaters)?data.repeaters.filter(x=>Number.isFinite(x.lat)&&Number.isFinite(x.lon)):[];
   directoryLoaded=true;directoryCursor=cursor;
   drawExistingRepeaters();
   renderCompareRepeaterList();
  }catch(error){if(!directoryLoaded)$('repeaterDirectoryStatus').textContent='Repeater directory unavailable: '+error.message}
 }
 // Pick up added, renamed or moved repeaters. An open popup is left alone until the next check.
 async function refreshPlannerDirectory(){
  if(!directoryLoaded||document.hidden||$('labView').hidden||document.querySelector('#labMap .leaflet-popup'))return;
  try{if(await fetchDirectoryCursor()!==directoryCursor)await loadPlannerDirectory(true)}
  catch{/* Offline or restarting: try again at the next check. */}
 }
 setInterval(refreshPlannerDirectory,60000);
 // C3P_MAP_POLISH_V1: reveal directory markers only at local zoom levels.
 const DIRECTORY_MIN_ZOOM=12;
 function drawExistingRepeaters(){
  existingRepeatersLayer.clearLayers();
  const statusNode=$('repeaterDirectoryStatus');
  if(!directoryLoaded)return;
  if(!$('showExistingRepeaters').checked){statusNode.textContent='Existing repeaters hidden';return}
  if(labMap.getZoom()<DIRECTORY_MIN_ZOOM){statusNode.textContent='Zoom in to see nearby repeaters (zoom 12+)';return}
  const view=labMap.getBounds();const visible=directoryRepeaters.filter(r=>view.contains([r.lat,r.lon]));
  statusNode.textContent=visible.length+' repeaters in view';
  for(const r of visible){
   const marker=L.marker([r.lat,r.lon],{icon:L.divIcon({className:'',html:'<span style="display:block;background:#F59E0B;border:2px solid white;transform:rotate(45deg);width:13px;height:13px;margin:8px"></span>',iconSize:[28,28],iconAnchor:[14,14]})}).addTo(existingRepeatersLayer);
   const box=document.createElement('div');const title=document.createElement('strong');title.textContent=r.name||'Unnamed repeater';const info=document.createElement('p');info.textContent='Existing repeater';box.append(title,info);marker.bindPopup(box,{maxWidth:240,maxHeight:140});
  }
 }
 labMap.on('moveend',drawExistingRepeaters);
 $('showExistingRepeaters').onchange=()=>{if($('showExistingRepeaters').checked)existingRepeatersLayer.addTo(labMap);else labMap.removeLayer(existingRepeatersLayer);drawExistingRepeaters()};
 $('showConnectionPaths').onchange=()=>{if($('showConnectionPaths').checked)connectionPathsLayer.addTo(labMap);else labMap.removeLayer(connectionPathsLayer)};
 $('showAllConnectionPaths').onchange=()=>drawBackhaulPaths();
 function compactSitePopup(site){
  if(site.squares_fixed)return signalSitePopup(site);
  const box=document.createElement('div');const title=document.createElement('strong');title.textContent='Recommended site #'+site.rank;box.append(title);
  const name=networkReport?.selected_repeaters?.find(r=>r.public_key===site.network_backhaul?.preferred_repeater_id)?.name;
  const connection=site.backhaul_state==='modelled_pass_unverified'?'Likely connection'+(name?' to '+name:''):site.backhaul_state==='modelled_fail_requires_relay'?'Connection unlikely':'Connection uncertain';
  for(const text of [site.height_m+' m antenna height',km2(site.marginal_modelled_local_area_m2)+' potential improvement area',connection,'Predicted only; see sidebar']){const p=document.createElement('p');p.textContent=text;box.append(p);}return box;
 }
 function linkText(site){
  const link=site.network_backhaul||{},name=link.preferred_repeater_name;
  return link.state==='pass'?'Likely link to '+name:link.state==='fail'?'No likely link; needs another repeater between':name?'Possible link to '+name:'Link not assessed';
 }
 function signalSitePopup(site){
  const box=document.createElement('div');const title=document.createElement('strong');title.textContent='Suggested site #'+site.rank;box.append(title);
  for(const text of ['Good signal in '+site.squares_fixed+' weak squares, typically '+site.typical_signal_dbm+' dBm',site.height_m+' m antenna on ground '+site.ground_m+' m high',linkText(site),'Predicted, not measured']){const p=document.createElement('p');p.textContent=text;box.append(p)}
  return box;
 }
 function networkExplanation(site){
  if(!site.network_backhaul)return '';
  const key=site.network_backhaul.preferred_repeater_id;
  const name=networkReport?.selected_repeaters?.find(r=>r.public_key===key)?.name||key||'unknown';
  return site.backhaul_state==='modelled_pass_unverified'?'Modelled backhaul to '+name+'; onward connectivity unverified':site.backhaul_state==='modelled_fail_requires_relay'?'No viable assessed evidence-backed path; relay or field investigation required':'Backhaul unknown; local potential only';
 }
 function backhaulPlanning(site){
  const candidate={transmit_power_dbm:UK_RADIO.tx_dbm,antenna_gain_dbi:num('candidateGain'),system_loss_db:UK_RADIO.loss_db,receiver_sensitivity_dbm:UK_RADIO.sensitivity_dbm};
  const existing={transmit_power_dbm:UK_RADIO.tx_dbm,antenna_gain_dbi:UK_RADIO.existing_gain_dbi,system_loss_db:UK_RADIO.loss_db,receiver_sensitivity_dbm:UK_RADIO.sensitivity_dbm};
  const nearby=directoryRepeaters.filter(r=>distanceKm(site.lat,site.lon,r.lat,r.lon)<=UK_RADIO.search_radius_km).slice(0,500);
  return {area:{...bounds},candidate_height_m:site.height_m,existing_height_m:UK_RADIO.existing_height_m,max_radius_km:UK_RADIO.search_radius_km,radio_frequency_mhz:UK_RADIO.frequency_mhz,fresnel_clearance_fraction:0.6,
   rf_configuration:{frequency_mhz:UK_RADIO.frequency_mhz,candidate,existing_repeaters:Object.fromEntries(nearby.map(r=>{const p=networkReport?.existing_radio_profiles?.[r.public_key];return [r.public_key,p?{transmit_power_dbm:p.transmit_power_dbm,antenna_gain_dbi:p.transmit_antenna_gain_dbi,system_loss_db:p.transmit_system_loss_db,receiver_sensitivity_dbm:p.receiver_sensitivity_dbm}:existing]}))}};
 }
 function pathKind(p,chosenGain){
  if(p.rf_diagnostics?.propagation_model==='crc_p1812'){
   const c=chosenGain?.paths?.find(x=>x.public_key===p.public_key&&x.terrain_status===p.terrain_status);
   return p.rf_diagnostics.status!=='calculated'||!Number.isFinite(c?.minimum_margin_db)||typeof c.screened_plausible!=='boolean'?'unknown':c.screened_plausible?'clear':'blocked';
  }
  if(p.terrain_status==='terrain_blocked'||p.fresnel_status==='insufficient_fresnel_clearance')return 'blocked';
  const rf=p.rf_diagnostics||{};
  if(p.terrain_status!=='terrain_clear'||p.fresnel_status!=='sufficient_fresnel_clearance')return 'unknown';
  if(rf.status!=='calculated')return 'unknown';
  const c=chosenGain?.paths?.find(x=>x.public_key===p.public_key&&x.terrain_status===p.terrain_status);
  if(!c||c.minimum_margin_db==null)return 'unknown';
  return c.screened_plausible?'clear':'blocked';
 }
 // Draw the nearest five assessed paths by default. Retain all results below the map.
 function drawBackhaulPaths(){
  connectionPathsLayer.clearLayers();
  if(!lastBackhaul)return;
  const {site,choice,paths}=lastBackhaul;
  const valid=paths.filter(p=>Number.isFinite(p.lat)&&Number.isFinite(p.lon));
  valid.sort((a,b)=>{
   const da=Number.isFinite(a.distance_km)?a.distance_km:distanceKm(site.lat,site.lon,a.lat,a.lon);
   const db=Number.isFinite(b.distance_km)?b.distance_km:distanceKm(site.lat,site.lon,b.lat,b.lon);
   const preferred=site.network_backhaul?.preferred_repeater_id;
   return Number(b.public_key===preferred)-Number(a.public_key===preferred)||Number(typeof evidenceSelected !== 'undefined' && evidenceSelected.has(b.public_key))-Number(typeof evidenceSelected !== 'undefined' && evidenceSelected.has(a.public_key))||da-db || String(a.public_key||'').localeCompare(String(b.public_key||''));
  });
  const displayed=$('showAllConnectionPaths').checked?valid:valid.slice(0,5);
  for(const p of displayed){
   const kind=pathKind(p,choice);
   const color=kind==='clear'?'#00E599':kind==='blocked'?'#EF4444':'#64748B';
   L.polyline([[site.lat,site.lon],[p.lat,p.lon]],{
    color,weight:1.5,opacity:.65,
    dashArray:kind==='unknown'?'5 5':undefined,interactive:false
   }).addTo(connectionPathsLayer);
  }
  if(!$('showConnectionPaths').checked)labMap.removeLayer(connectionPathsLayer);
  const node=$('siteBackhaulMessage');
  if(node&&node.dataset.baseStatus){
   node.textContent=node.dataset.baseStatus+' · '+displayed.length+' of '+valid.length+' available paths drawn.';
  }
 }
 async function inspectBackhaul(site,version){
  lastBackhaul=null;connectionPathsLayer.clearLayers();$('siteBackhaulResults').replaceChildren();
  const statusNode=$('siteBackhaulMessage');statusNode.textContent='Screening terrain, Fresnel and theoretical RF links…';
  try{
   const d2AuthToken=$('d2Token')?.value.trim()||'';
   const backhaulHeaders={'Content-Type':'application/json'};
   if(d2AuthToken)backhaulHeaders['Authorization']='Bearer '+d2AuthToken;
   const response=await fetch('/api/lab/c3/backhaul',{method:'POST',headers:backhaulHeaders,body:JSON.stringify({site:{id:site.site_id||String(site.rank),lat:site.lat,lon:site.lon,height_m:site.height_m},planning:backhaulPlanning(site)})});
   const data=await response.json();if(version!==inspectionId)return;
   if(!response.ok)throw Error(data.detail||data.error||'Backhaul HTTP '+response.status);
   const gain=num('candidateGain');const choice=(data.antenna_options||[]).find(x=>x.gain_dbi===gain);
   const paths=[...(data.site?.paths||[])];
   const preferred=site.network_backhaul?.preferred_repeater_id;
   if(networkReport)paths.sort((a,b)=>Number(b.public_key===preferred)-Number(a.public_key===preferred)||Number(typeof evidenceSelected !== 'undefined' && evidenceSelected.has(b.public_key))-Number(typeof evidenceSelected !== 'undefined' && evidenceSelected.has(a.public_key)));
   statusNode.dataset.baseStatus=paths.length+' paths assessed or attempted · '+(choice?.screened_path_count??0)+' theoretical screened paths at '+gain+' dBi · none verified.';
   lastBackhaul={site,choice,paths};
   drawBackhaulPaths();
   const chosenMarker=siteMarkers.get(Number(site.rank));
   if(chosenMarker){chosenMarker.setPopupContent(compactSitePopup(site));}
   if(!paths.length){const p=document.createElement('p');p.textContent='No existing repeaters within the search radius.';$('siteBackhaulResults').append(p)}
   for(const p of paths){
    const kind=pathKind(p,choice);
    const color=kind==='clear'?'#00E599':kind==='blocked'?'#EF4444':'#64748B';
    // Map lines are rendered from the full cached result by drawBackhaulPaths().
    const row=document.createElement('div');row.className='c3-path';const head=document.createElement('strong');head.textContent=(p.name||'Unnamed repeater')+' · '+kind;
    const detail=document.createElement('small');const rf=(choice?.paths||[]).find(x=>x.public_key===p.public_key&&x.terrain_status===p.terrain_status);
    detail.textContent=(Number.isFinite(p.distance_km)?p.distance_km.toFixed(2)+' km · ':'')+'terrain '+p.terrain_status+' · Fresnel '+(p.fresnel_status||'unknown')+(p.rf_diagnostics?.propagation_model==='crc_p1812'?' (diagnostic only; P.1812)':'')+' · '+(rf?.minimum_margin_db!=null?'minimum bidirectional margin '+rf.minimum_margin_db.toFixed(1)+' dB':'RF margin unavailable')+' · evidence '+(p.repeater_evidence_tier||'unknown')+' · '+(p.location_source==='user_confirmed'?'user-confirmed position, estimated '+p.height_range_m.join('–')+' m':'published position, assumed height')+(p.height_range_assessment?' · both height bounds '+(p.height_range_assessment.both_terrain_clear&&p.height_range_assessment.both_fresnel_sufficient?'terrain/Fresnel pass':'not both passing'):'')+' · unverified';
    row.append(head,detail);$('siteBackhaulResults').append(row);
   }
   const alternatives=document.createElement('p');alternatives.className='hint';alternatives.textContent=(data.antenna_options||[]).map(x=>x.gain_dbi+' dBi: '+x.screened_path_count+' theoretical screened paths'+(data.confirmed_locations_applied?' ('+x.robust_height_range_path_count+' confirmed paths pass both height bounds)':'')).join(' · ')+' · '+(data.confirmed_locations_applied?'User-confirmed positions and estimated height bounds used for assessed paths; other repeaters retain published positions.':'Published repeater positions and assumed height used.')+' · Existing antenna gain assumed '+UK_RADIO.existing_gain_dbi+' dBi. RF connectivity unverified.';$('siteBackhaulResults').append(alternatives);
  }catch(error){if(version===inspectionId){statusNode.textContent='Backhaul assessment unavailable: '+error.message;lastBackhaul=null;connectionPathsLayer.clearLayers()}}
 }
 async function selectSite(site){
  const version=++inspectionId;
   selectedSite=site;renderCompareRepeaterList();drawCompareWardrive();document.querySelectorAll('.c3-site').forEach(x=>x.setAttribute('aria-pressed',String(Number(x.dataset.rank)===site.rank)));
  if(site.squares_fixed){if(!labMap.getBounds().contains([site.lat,site.lon]))labMap.panTo([site.lat,site.lon])}
  else labMap.setView([site.lat,site.lon],Math.max(labMap.getZoom(),12));
  void showPicture(site);
  // Each inspection uses the selected site's own height and rank.
  inspect(site);inspectBackhaul(site,version);
 }
  async function inspect(site){
   const version=++coverageVersion;selectedSite=site;lastCoverageResult=null;clearCompareLayers();
   inspectionNote('Assessing conditional RF coverage at '+site.height_m+' m…');$('compareStatus').textContent='Calculating RF coverage…';
   try{
     if(!(site.squares_fixed?$('showCompareSquares'):$('showSiteCoverage')).checked){inspectionNote(site.squares_fixed?'Tick “1 km comparison squares” to compare this site with existing repeaters.':'Coverage overlay hidden.');$('compareStatus').textContent=site.squares_fixed?'Comparison squares are off.':'';return}
     const {area,cellSize}=compareBoundary(site);
     const payload=buildAssessment(area,[site.lat,site.lon],site.height_m);
     payload.cell_size_m=cellSize;
     if(compareSelected.size){
       payload.active_repeater_ids=[...compareSelected].sort();
       payload.existing_antenna_height_m=UK_RADIO.existing_height_m;
       payload.existing_radio_profiles=Object.fromEntries(payload.active_repeater_ids.map(id=>[id,(!compareOverride&&networkReport?.existing_radio_profiles?.[id])||radio(UK_RADIO.existing_gain_dbi)]));
     }
     const response=await fetch('/api/lab/coverage-assessment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
     const result=await response.json();if(version!==coverageVersion)return;
     if(!response.ok)throw Error(result.detail||result.error||'RF inspection failed');
     lastCoverageResult=result;drawCompareCoverage(result);
   }catch(err){if(version===coverageVersion){$('compareStatus').textContent='Comparison unavailable: '+err.message;inspectionNote('RF inspection unavailable: '+err.message,true)}}
 }
  $('showDrivenSquares').onchange=drawDriven;
  $('showCompareSquares').onchange=()=>{clearCompareLayers();if(selectedSite)inspect(selectedSite)};
  $('plannerSiteType').addEventListener('change',settingsChanged);
  siteHeatmap.strengthSlider($('plannerStrength'));
  $('showSiteCoverage').onchange=()=>{if(selectedSite?.squares_fixed){void showPicture(selectedSite);return}++inspectionId;clearCompareLayers();updateCompareVisibility();if(selectedSite){const site=selectedSite;inspect(site);inspectBackhaul(site,inspectionId)}else inspectionNote('Coverage overlay hidden.');};
 // Results belong to the settings they were calculated with.
 for(const id of ['candidateGain','maxCandidateHeight'])$(id).addEventListener('change',settingsChanged);
 function settingsChanged(){
  if(!running&&!siteMarkers.size)return;
  clearResults();$('plannerStatus').hidden=false;
  note('Settings changed. Find locations again to update the recommendations.');status('Settings changed. Find locations again.');
 }
 function showSignalPlan(report,sites){
  signalReport=report;drawDriven();showRedrive(report.redrive||[]);
  const s=report.summary,weak=s.weak+s.silent,basis=report.extra_loss_basis;
  $('plannerTechnicalSummary').textContent=s.driven+' squares driven in the last 180 days ('+s.good+' good, '+s.weak+' weak, '+s.silent+' silent'+(s.likely?', '+s.likely+' probably covered now by a newer repeater':'')+') · '+s.places_considered+' high points modelled · predictions reduced by '+report.extra_loss_db+' dB '+(basis?'measured at '+basis.slice(0,3).join(', '):'(assumed: too few surveyed repeaters here)')+(s.complete?'':' · time limit reached, so some places were not checked');
  for(const site of sites){
   const pin=L.marker([site.lat,site.lon],{icon:L.divIcon({className:'',html:'<div class="c3-ranked-pin">'+Number(site.rank)+'</div>',iconSize:[26,26],iconAnchor:[13,13]})}).bindPopup(signalSitePopup(site),{maxWidth:250,autoPanPaddingTopLeft:[12,85]}).addTo(pins);
   siteMarkers.set(Number(site.rank),pin);pin.on('click',()=>selectSite(site));
   const row=document.createElement('button');row.type='button';row.className='c3-site';row.dataset.rank=String(site.rank);row.setAttribute('aria-pressed','false');
   const title=document.createElement('strong');title.textContent='#'+site.rank+' · good signal in '+site.squares_fixed+' weak squares';
   const detail=document.createElement('small');detail.textContent=site.lat.toFixed(5)+', '+site.lon.toFixed(5)+' · '+site.height_m+' m antenna, ground '+site.ground_m+' m';
   const link=document.createElement('small');link.textContent=linkText(site)+' (predicted)';
   row.append(title,detail,link);row.onclick=()=>{pin.openPopup();selectSite(site)};$('c3PlannerSites').append(row);
  }
  if(sites.length){
   note('Together these sites should give good signal in '+Math.min(weak,s.fixed)+' of the '+weak+' weak squares you have driven. '+(s.likely?s.likely+' more '+(s.likely===1?'is':'are')+' probably covered now by a newer repeater and '+(s.likely===1?'needs':'need')+' a drive to check. ':'')+'Places you have not driven are not counted. Check access and permission before planning a site.');
   labMap.fitBounds(L.latLngBounds(report.squares.filter(q=>q.fixed_by).flatMap(q=>[[q.bounds[0],q.bounds[1]],[q.bounds[2],q.bounds[3]]]).concat(sites.map(x=>[x.lat,x.lon]))).pad(.1),{maxZoom:13});
   status(sites.length+(sites.length===1?' location':' locations')+' ready.');$('plannerStatus').hidden=true;void selectSite(sites[0]);
  }else{
   note(!s.driven?'No drives in this area in the last 180 days. Drive it with WarDriver first, so the planner knows where signal is weak.':!weak?'Every square you have driven here already has good signal.':'There are '+weak+' weak squares here, but no single place would fix at least two of them. Try a taller antenna or a wider area.',true);
   status('No sites suggested; see the explanation in Candidates.',true);
  }
 }
 $('planButton').onclick=async()=>{
  if(!bounds||running)return;
  const version=++runId;running=true;$('planButton').disabled=true;clearResults();const current=runId;
  try{
   const area={...bounds};const center=[(area.south+area.north)/2,(area.west+area.east)/2];
   const payload={planning:planning(area),assessment:buildAssessment(area,center,num('maxCandidateHeight'))};
   await loadPlannerDirectory();drawExistingRepeaters();
   note('Calculating terrain and RF assessments across the selected area…');status('Finding repeater locations…');
   let response=await fetch('/api/lab/plan/signal',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({area,height:num('maxCandidateHeight'),gain:num('candidateGain'),site_type:$('plannerSiteType').value})});
   let report=await response.json();if(current!==runId)return;
   // Servers without the native radio engine keep the earlier planner.
   if(report.code==='native_required'){
    response=await fetch('/api/lab/plan/c3',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    report=await response.json();if(current!==runId)return;
   }
   if(!response.ok)throw Error(report.detail||report.error||'Planner HTTP '+response.status);
   const sites=Array.isArray(report.recommendations)?report.recommendations:[];
   if(report.network_aware){networkReport=report.network_aware;compareOverride=false;compareSelected.clear();evidenceSelected.clear();for(const id of networkReport.selected_ids||[]){if(/^[0-9a-f]{64}$/.test(id)&&(!directoryLoaded||directoryRepeaters.some(r=>r.public_key===id))&&evidenceSelected.size<MAX_COMPARE_SELECTED){evidenceSelected.add(id);compareSelected.add(id);}}renderCompareRepeaterList();if(!report.squares){$('compareShowWardrive').checked=true;drawCompareWardrive()}}
   if(report.squares){showSignalPlan(report,sites);return}
   const summary=report.assessment_summary||{};
   const evidenceWarning=(report.reception_context_summary?.sampled?' · Nearby evidence is sampled and incomplete.':'')+(report.reception_context_summary?.status==='unavailable'?' · Nearby evidence unavailable.':'')+(report.observation_sampling?.sampled?' · Partial wardriving sample; unsampled areas are unknown.':'')+(report.current_evidence?.stale_cells?' · '+report.current_evidence.stale_cells+' stale survey cells excluded.':'')+(report.current_evidence?.insufficient_recent_cells?' · '+report.current_evidence.insufficient_recent_cells+' cells have insufficient recent evidence.':'');
   const weighted=sites.reduce((s,x)=>s+(Number(x.weighted_marginal_area_m2_equivalent)||0),0);
   $('plannerTechnicalSummary').textContent=sites.length+' recommended sites · '+km2(weighted)+'-equivalent evidence-weighted modelled coverage (may include unverified local alternatives) · screening grid '+(report.screening_cell_size_m||1000)+' m · '+(summary.incomplete?.length||0)+' incomplete, '+(summary.skipped?.length||0)+' skipped options. Final 1 km inspection is local to each selected site.'+evidenceWarning;
   note(sites.length+' recommended locations. '+((summary.incomplete?.length||summary.skipped?.length)?'Some locations could not be fully assessed. ':'')+'Predictions are not field verified.');
   for(const site of sites){
    const pin=L.marker([site.lat,site.lon],{icon:L.divIcon({className:'',html:'<div class="c3-ranked-pin">'+Number(site.rank)+'</div>',iconSize:[26,26],iconAnchor:[13,13]})}).bindPopup((()=>{
      const popup=compactSitePopup(site);
      const details=document.createElement('details');
      const summary=document.createElement('summary');
      summary.textContent='Nearby reception evidence';
      const evidence=document.createElement('div');
      evidence.textContent=d4ContextText(site);
      details.append(summary,evidence);
      popup.append(details);
      return popup;
    })(),{maxWidth:250,maxHeight:160,autoPanPaddingTopLeft:[12,85],autoPanPaddingBottomRight:[12,20]}).addTo(pins);

    siteMarkers.set(Number(site.rank),pin);
    pin.on('click',()=>selectSite(site));
    const row=document.createElement('button');row.type='button';row.className='c3-site';row.dataset.rank=String(site.rank);row.setAttribute('aria-pressed','false');const title=document.createElement('strong');title.textContent='#'+site.rank+' · '+site.lat.toFixed(5)+', '+site.lon.toFixed(5);
    const detail=document.createElement('small');detail.textContent=site.height_m+' m · '+km2(site.marginal_modelled_local_area_m2)+' potential improvement area';
    if(site.network_backhaul){const extra=document.createElement('small');const key=site.network_backhaul.preferred_repeater_id;const name=report.network_aware?.selected_repeaters?.find(r=>r.public_key===key)?.name;extra.textContent=site.backhaul_state==='modelled_pass_unverified'?'Likely connection'+(name?' to '+name:'')+' (unverified)':site.backhaul_state==='modelled_fail_requires_relay'?'Connection unlikely; relay may be needed':'Connection uncertain';row.append(title,detail,extra);}else row.append(title,detail);row.onclick=()=>{pin.openPopup();selectSite(site)};$('c3PlannerSites').append(row);
   }
   if(sites.length){
    labMap.fitBounds(L.latLngBounds(sites.map(s=>[s.lat,s.lon])).pad(.18),{maxZoom:13});
    status(sites.length+' locations ready.');$('plannerStatus').hidden=true;
    if(networkReport){$('showSiteCoverage').checked=true;updateCompareVisibility();void selectSite(sites[0]);}
   }else{
    const complete=Number(summary.assessed_complete_options||0);
    const unfinished=(summary.incomplete||[]).length;
    const skipped=(summary.skipped||[]).length;
    const sample=(summary.incomplete||[]).find(x=>x.computation_limits||x.status);
    const reason=sample ? ' First incomplete: '+String(sample.status||'unknown')+
      ' / '+meshcoreRfStatusLabel(sample.computation_limits?.status)+'.' : '';
    const explanation=report.network_aware && !report.network_aware.complete_options_with_modelled_backhaul ? 'No complete option has a modelled link to a recently observed repeater. Missing evidence is not proof of inactivity.' : complete===0
      ? 'No complete RF site-height assessments; no locations can be ranked.'
      : 'RF assessment completed, but no site produced positive additional modelled coverage.';
    note(explanation+' '+complete+' complete, '+unfinished+' incomplete, '+skipped+
      ' skipped. Screening grid: '+(report.screening_cell_size_m||'unknown')+' m.'+reason,true);
    status('No recommendations available; see the assessment explanation below.',true);
   }
  }catch(err){if(current===runId){note('Planning unavailable: '+err.message,true);status('Planning unavailable.',true)}}
  finally{running=false;if(bounds)$('planButton').disabled=false}
 };
 function activate(planner){$('manualSiteView').hidden=true;$('manualSiteTab').classList.remove('active');if(planner)loadPlannerDirectory();$('mapView').hidden=planner;$('labView').hidden=!planner;$('mapTab').classList.toggle('active',!planner);$('labTab').classList.toggle('active',planner);if(planner)requestAnimationFrame(()=>{labMap.invalidateSize();drawExistingRepeaters()});else requestAnimationFrame(()=>map.invalidateSize())}
 $('mapTab').onclick=()=>activate(false);$('labTab').onclick=()=>activate(true);window.addEventListener('resize',()=>{if(!$('labView').hidden)labMap.invalidateSize()});
})();

// D2-dev.3: heard-repeaters on the Reception Map; no automatic authenticated scans.
// The token exists only in the visible password input, never browser storage or URL.
(function(){
 'use strict';
 const el=id=>document.getElementById(id);
 const state={rows:new Map(),loaded:false,selectedKey:null,picking:false,scanStatus:'not_checked'};
 const preview=L.layerGroup().addTo(map);
 const msg=text=>{el('d2Message').textContent=text};
 const validPoint=(lat,lon)=>typeof lat==='number'&&Number.isFinite(lat)&&lat>=-90&&lat<=90&&typeof lon==='number'&&Number.isFinite(lon)&&lon>=-180&&lon<=180&&!(lat===0&&lon===0);
 const evidence=key=>state.rows.get(key);
 const heardRecord=key=>heard.find(r=>r.public_key===key);
 const selectedRecord=()=>evidence(state.selectedKey)||heardRecord(state.selectedKey);
 const showPanel=()=>{el('d2MapPanel').hidden=false;el('d2Open').setAttribute('aria-expanded','true')};
 const closePanel=()=>{el('d2MapPanel').hidden=true;el('d2Open').setAttribute('aria-expanded','false')};
 const cancelPick=()=>{state.picking=false;el('d2PickNotice').hidden=true;preview.clearLayers()};
 const refreshSelection=()=>{
  const r=selectedRecord(),e=evidence(state.selectedKey),confirmed=e?.confirmed_location;
  el('d2Selected').hidden=!r;
  if(!r)return;
  el('d2Name').textContent=r.name||state.selectedKey.slice(0,12);
  const count=e?.likely_packet_count??r.likely_count??0;
  el('d2Evidence').textContent=!state.loaded
   ? `${count} likely receptions shown · eligibility not checked`
   : e?`${e.independent_d1_survey_count} separate drives · ${e.likely_packet_count} likely packets · ${e.eligibility_state}`
   :'Historical heard evidence · no drives that qualify yet';
  const publishedLat=e?.published_lat??r.lat,publishedLon=e?.published_lon??r.lon;
  el('d2Published').textContent=`Published directory position: ${publishedLat??'unknown'}, ${publishedLon??'unknown'} (approximate)`;
  el('d2LocationStatus').textContent=confirmed?'Location confirmed by user; RF link not verified.':'Physical location not confirmed.';
  el('d2Lat').value=confirmed?.lat??'';
  el('d2Lon').value=confirmed?.lon??'';
  el('d2HeightMin').value=confirmed?.height_min_m??5;
  el('d2HeightMax').value=confirmed?.height_max_m??8;
  const eligible=Boolean(e?.eligible_for_location_confirmation);
  el('d2Pick').disabled=!eligible;
  el('d2Save').disabled=!eligible;
  el('d2Withdraw').disabled=!confirmed;
 };
 const choose=key=>{state.selectedKey=key;cancelPick();refreshSelection();showPanel();if(!state.loaded)msg('Enter the upload token and check eligibility before confirming a location.')};
 const post=async(path,body)=>{
  const token=el('d2Token').value.trim();if(!token)throw Error('Enter the existing upload token first');
  const res=await fetch(path,{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','Authorization':'Bearer '+token},body:JSON.stringify(body)});
  let data;try{data=await res.json()}catch{throw Error('Unexpected server response (HTTP '+res.status+')')}
  if(!res.ok)throw Error(data.error||'HTTP '+res.status);return data;
 };
 const reload=async()=>{
  const data=await post('/api/d2/location-candidates',{});
  state.rows=new Map((data.repeaters||[]).map(r=>[r.public_key,r]));
  state.loaded=true;state.scanStatus=data.status;
  render();refreshSelection();
  const count=state.rows.size;
  msg(`${data.summary.eligible_repeaters} eligible · ${count} observed/confirmed records · ${data.status} scan.${data.status==='partial'?' Missing evidence is undetermined.':''}`);
 };
 const popupFor=(r,e)=>{
  const node=document.createElement('div');node.className='d2-popup';
  const title=document.createElement('strong');title.textContent=r.name||r.public_key.slice(0,12);node.append(title);
  const status=document.createElement('p');status.textContent=e?.confirmed_location?'✓ Location confirmed':e?.eligible_for_location_confirmation?'Eligible to confirm':e?'Observed · not eligible':'Heard · eligibility not checked';node.append(status);
  const count=document.createElement('p');count.textContent=(e?.likely_packet_count??r.likely_count??0)+' likely packet matches';node.append(count);
  const disclaimer=document.createElement('p');disclaimer.textContent='Likely last-hop ≠ direct RF verification';node.append(disclaimer);
  const button=document.createElement('button');button.type='button';button.textContent=e?.eligible_for_location_confirmation?'Confirm / edit location':'View evidence / location';
  button.addEventListener('click',()=>{map.closePopup();choose(r.public_key)});node.append(button);
  return node;
 };
 const renderMarkers=(layer,heardRows,selectedKeys)=>{
  if(!el('d2HeardLayer').checked)return;
  const shown=new Map();
  for(const r of heardRows){if(selectedKeys.size&&!selectedKeys.has(r.public_key))continue;shown.set(r.public_key,r)}
  // Heard repeaters from the eligibility check may be absent from the bounded reception sample.
  // Never show directory-only or confirmed-only records without packet evidence.
  if(!selectedKeys.size&&!el('session').value&&state.loaded){
   for(const e of state.rows.values()){
    if(e.likely_packet_count>0&&!shown.has(e.public_key))shown.set(e.public_key,{public_key:e.public_key,name:e.name,lat:e.published_lat,lon:e.published_lon,likely_count:e.likely_packet_count});
   }
  }
  // Each repeater is labelled with the shortest public-key prefix (1, 2 or 3
  // bytes) that tells it apart from the other repeaters shown. Zoomed out,
  // repeaters closer than ~44 px are grouped into a numbered circle.
  const items=[];
  for(const r of shown.values()){
   const e=evidence(r.public_key),confirmed=e?.confirmed_location;
   const lat=confirmed?.lat??r.lat,lon=confirmed?.lon??r.lon;
   if(!validPoint(lat,lon))continue;
   items.push({r,e,confirmed,lat,lon});
  }
  const keys=items.map(x=>String(x.r.public_key||'').toUpperCase());
  const shortId=key=>{
   for(const n of [2,4,6]){const p=key.slice(0,n);if(keys.filter(k=>k.startsWith(p)).length<=1)return p}
   return key.slice(0,8);
  };
  const status=x=>x.confirmed?'confirmed':x.e?.eligible_for_location_confirmation?'eligible':'heard';
  const groups=[],radius=44,clusterBelowZoom=12,zoom=map.getZoom();
  for(const x of items){
   const pt=map.project([x.lat,x.lon],zoom);
   // Chosen repeaters are always labelled individually, never grouped.
   const g=!selectedKeys.size&&zoom<clusterBelowZoom&&groups.find(g=>g.pt.distanceTo(pt)<radius);
   if(g)g.members.push(x);else groups.push({pt,members:[x]});
  }
  for(const g of groups){
   if(g.members.length>1){
    const bounds=L.latLngBounds(g.members.map(x=>[x.lat,x.lon]));
    const kinds=['confirmed','eligible','heard'].filter(k=>g.members.some(x=>status(x)===k));
    const pips=kinds.map(k=>'<i class="rp-pip rp-pip--'+k+'"></i>').join('');
    const size=g.members.length>=100?44:g.members.length>=10?40:36;
    L.marker(bounds.getCenter(),{icon:L.divIcon({className:'',html:'<span class="rp-cluster" style="width:'+size+'px;height:'+size+'px"><b>'+g.members.length+'</b><span class="rp-pips">'+pips+'</span></span>',iconSize:[size,size],iconAnchor:[size/2,size/2]}),
     title:g.members.length+' heard repeaters — tap to zoom in',keyboard:true})
     .on('click',()=>map.fitBounds(bounds.pad(.4),{maxZoom:Math.max(zoom+2,clusterBelowZoom)}))
     .addTo(layer);
    continue;
   }
   const x=g.members[0],id=shortId(String(x.r.public_key||'').toUpperCase()),kind=status(x);
   const label=(x.confirmed?'✓ ':'')+id;
   const marker=L.marker([x.lat,x.lon],{icon:L.divIcon({className:'',html:'<span class="rp-tag rp-tag--'+kind+(selectedKeys.size?' rp-tag--chosen" style="--chosen:'+repeaterColor(x.r.public_key):'')+'">'+escapeHTML(label)+'</span>',iconSize:null,iconAnchor:[0,0]}),
    title:(x.r.name||id)+' ('+id+')',keyboard:true});
   marker.bindPopup(popupFor(x.r,x.e)).addTo(layer);
   if(x.confirmed&&validPoint(x.r.lat,x.r.lon)&&(x.r.lat!==x.lat||x.r.lon!==x.lon)){
    L.polyline([[x.r.lat,x.r.lon],[x.lat,x.lon]],{color:'#F59E0B',dashArray:'4 5',weight:2,opacity:.7}).addTo(layer);
   }
  }
 };
 el('d2Open').addEventListener('click',()=>{if(el('d2MapPanel').hidden)showPanel();else closePanel()});
 el('d2Close').addEventListener('click',()=>{cancelPick();closePanel()});
 el('d2HeardLayer').addEventListener('change',render);
 el('d2Load').addEventListener('click',async()=>{
  el('d2Load').disabled=true;msg('Scanning passive evidence…');
  try{await reload()}catch(error){msg(error.message)}finally{el('d2Load').disabled=false}
 });
 el('d2Pick').addEventListener('click',()=>{
  if(!evidence(state.selectedKey)?.eligible_for_location_confirmation)return;
  state.picking=true;closePanel();el('d2PickNotice').hidden=false;map.closePopup();
 });
 el('d2CancelPick').addEventListener('click',()=>{cancelPick();showPanel()});
 map.on('click',event=>{
  if(!state.picking)return;
  const {lat,lng}=event.latlng;
  if(!validPoint(lat,lng))return;
  state.picking=false;el('d2PickNotice').hidden=true;
  el('d2Lat').value=lat.toFixed(6);el('d2Lon').value=lng.toFixed(6);
  preview.clearLayers();L.circleMarker([lat,lng],{radius:9,color:'#fff',fillColor:'#F59E0B',fillOpacity:.85,weight:2}).addTo(preview);
  showPanel();msg('Position selected. Review coordinates and estimated antenna heights, then confirm.');
 });
 el('d2Save').addEventListener('click',async()=>{
  const e=evidence(state.selectedKey);if(!e?.eligible_for_location_confirmation)return;
  const fields=['d2Lat','d2Lon','d2HeightMin','d2HeightMax'];
  if(fields.some(id=>el(id).value.trim()===''||!el(id).checkValidity())){msg('Enter valid coordinates and height range.');return}
  const obj={public_key:e.public_key,lat:Number(el('d2Lat').value),lon:Number(el('d2Lon').value),height_min_m:Number(el('d2HeightMin').value),height_max_m:Number(el('d2HeightMax').value)};
  if(obj.height_min_m>obj.height_max_m){msg('Minimum antenna height must not exceed maximum.');return}
  el('d2Save').disabled=true;
  try{await post('/api/d2/locations/confirm',obj);cancelPick();await reload();msg('Location confirmed. RF connectivity remains unverified.')}
  catch(error){msg(error.message);refreshSelection()}
 });
 el('d2Withdraw').addEventListener('click',async()=>{
  const e=evidence(state.selectedKey);if(!e?.confirmed_location)return;
  if(!window.confirm('Withdraw this location confirmation? The directory position will remain unchanged.'))return;
  el('d2Withdraw').disabled=true;
  try{await post('/api/d2/locations/withdraw',{public_key:e.public_key});cancelPick();await reload();msg('Location confirmation withdrawn.')}
  catch(error){msg(error.message);refreshSelection()}
 });
 // Never persist the token or expose confirmed coordinates in unauthenticated API responses.
 L.DomEvent.disableClickPropagation(el('d2MapPanel'));
 L.DomEvent.disableScrollPropagation(el('d2MapPanel'));
 L.DomEvent.disableClickPropagation(el('d2PickNotice'));
 window.d2MapUI={renderMarkers};
 render();
})();

(()=>{
 const $=id=>document.getElementById(id);
 let map, marker, point, wide, near, detailLayer, linkLayer, heat, generation=0, busy=false, assessed=false;
 const text=(id,value)=>$(id).textContent=value;
 const toggles=[['manualSiteWide',()=>wide],['manualSiteNear',()=>near],['manualSiteDetail',()=>detailLayer],['manualSiteLinks',()=>linkLayer]];
 $('manualSiteTab').onclick=()=>{
  $('mapView').hidden=true;$('labView').hidden=true;$('manualSiteView').hidden=false;
  $('mapTab').classList.remove('active');$('labTab').classList.remove('active');$('manualSiteTab').classList.add('active');
  if(!map){map=L.map('manualSiteMap',{preferCanvas:true}).setView([54.5,-2.5],6);
   L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(map);
   wide=L.layerGroup();near=L.layerGroup();detailLayer=L.layerGroup();linkLayer=L.layerGroup();
   for(const [id,getLayer] of toggles)if($(id).checked)getLayer().addTo(map);
   terrainArea.limit(map);
   map.on('click',e=>{if(!terrainArea.contains(e.latlng)){if(!busy)text('manualSiteStatus',terrainArea.NO_TERRAIN);return;}generation++;point=e.latlng;if(marker)marker.remove();marker=L.marker(point,{icon:L.divIcon({className:"",html:'<div class="c3-ranked-pin">+</div>',iconSize:[26,26],iconAnchor:[13,13]})}).addTo(map);clearResults();text('manualSiteLocation',point.lat.toFixed(5)+', '+point.lng.toFixed(5));text('manualSiteResults','');text('manualSiteDiagnostics','');text('manualSiteStatus','Ready to assess.');$('manualSiteRun').disabled=busy;});
  }requestAnimationFrame(()=>map.invalidateSize());
 };
 for(const [id,getLayer] of toggles)$(id).onchange=()=>{if(map){const layer=getLayer();if($(id).checked)layer.addTo(map);else layer.remove();}};
 $('manualSiteType').onchange=()=>showHeat();siteHeatmap.strengthSlider($('manualSiteStrength'));
 // A picture belongs to the height and antenna it was calculated with.
 for(const id of ['manualSiteHeight','manualSiteGain'])$(id).addEventListener('change',()=>{
  if(!point||(!busy&&!assessed))return;
  generation++;clearResults();text('manualSiteResults','');text('manualSiteDiagnostics','');
  text('manualSiteStatus','Settings changed. Assess the location again.');
 });
 function clearResults(){
  for(const layer of [wide,near,detailLayer,linkLayer])layer.clearLayers();
  if(heat){heat.layer?.remove();heat.ring.remove();heat.legend.remove();heat=null}
  $('manualSiteCoverage').replaceChildren();assessed=false;
 }
 // Redraw from values already on the page, so switching options is instant.
 function showHeat(){
  if(!heat)return;
  const {data,grid}=heat,type=$('manualSiteType').value,basis=data.site_types?.[type];
  heat.layer?.remove();heat.legend?.remove();
  heat.layer=siteHeatmap.overlay(map,data,grid,type);
  const area=siteHeatmap.summary(data,grid,type),box=$('manualSiteCoverage');box.replaceChildren();
  heat.legend=siteHeatmap.legend(area.adjusted,area.missing_share>.01).addTo(map);heat.ring.addTo(map);
  const km2=n=>Math.round(n).toLocaleString()+' km²';
  const names=basis?.repeaters||[],shown=names.slice(0,3).join(', ')+(names.length>3?' and '+(names.length-3)+' more':'');
  const note=basis?'Based on your drives past '+shown+': '+(basis.extra_loss_db>0?'signals there are about '+basis.extra_loss_db+' dB weaker than terrain alone predicts.':'signals there match what terrain alone predicts.')
   :type==='terrain'?'Full coverage from hills alone. Buildings and trees are ignored, so real coverage will be smaller.'
   :'Not enough drives near here to adjust for real conditions, so this is terrain only. Real coverage will be smaller.';
  const gap=area.missing_share>.01?'Your terrain data does not cover '+Math.max(1,Math.round(area.missing_share*100))+'% of this circle. Striped areas are unknown, not out of range.':'';
  for(const value of [(area.adjusted?'Likely reach (inside the line): ':'Dependable (inside the line): ')+km2(area.inside_km2),'Full coloured coverage: '+km2(area.total_km2),note,gap].filter(Boolean)){const p=document.createElement('p');p.textContent=value;box.append(p)}
 }
 async function loadHeat(body,token){
  const response=await fetch('/api/lab/site-heatmap',{method:'POST',headers:{'Content-Type':'application/json'},body});
  const data=await response.json();if(token!==generation)return false;
  if(!response.ok)throw Error(data.detail||data.error||'Coverage picture failed');
  heat={data,grid:siteHeatmap.decode(data),
   ring:L.circle(point,{radius:data.radius_km*1000,color:'#475569',weight:1,dashArray:'4 6',fill:false,interactive:false})};
  showHeat();map.fitBounds(siteHeatmap.summary(data,heat.grid,'terrain').view||heat.ring.getBounds(),{padding:[12,12]});return true;
 }
 function draw(result,layer,screening=false){if(!result)return;for(const c of result.cells||[]){if(!c.geometry)continue;let color='#64748B',label='Uncertain coverage';const e=c.existing_state,p=c.proposed_local_state,d=c.predicted_margin_improvement_db;
  if(e==='fail'&&p==='fail')continue;
  if(p==='pass'&&e==='fail'){color='#008F55';label='New coverage';}
  else if(p==='pass'&&e==='pass'){color=Number.isFinite(d)&&d>=3?'#EAB308':'#9333EA';label=color==='#EAB308'?'Improved reception':'Little or no improvement';}
  else if(e==='pass'&&p==='fail'){color='#2563EB';label='Existing coverage';}
  if(screening){const q=c.sample_point;if(q)L.circleMarker([q.lat,q.lon],{radius:5,color,weight:2,fillOpacity:.8}).bindPopup('Coarse screening sample · '+label+' · surrounding area not assessed').addTo(layer);continue;}
  L.geoJSON({type:'Feature',geometry:c.geometry,properties:{}},{style:{color,weight:0,fillOpacity:.5,dashArray:color==='#64748B'?'4 4':undefined}}).bindPopup(label+' · predicted only',{maxWidth:220}).addTo(layer);
 }}
 $('manualSiteRun').onclick=async()=>{if(!point||busy)return;busy=true;const token=++generation;$('manualSiteRun').disabled=true;clearResults();text('manualSiteStatus','Drawing the coverage picture…');text('manualSiteResults','');
  const body=JSON.stringify({lat:point.lat,lon:point.lng,height:Number($('manualSiteHeight').value),gain:Number($('manualSiteGain').value)});let heatStatus='';
  try{
   try{if(await loadHeat(body,token))heatStatus='Coverage picture ready. '}catch(e){if(token!==generation)return;heatStatus='No coverage picture: '+e.message+'. '}
   if(token!==generation)return;text('manualSiteStatus',heatStatus+'Checking links to other repeaters…');
   const response=await fetch('/api/lab/site-assessment',{method:'POST',headers:{'Content-Type':'application/json'},body});const r=await response.json();if(token!==generation)return;if(!response.ok)throw Error(r.detail||r.error||'Assessment failed');
   draw(r.coverage,wide,true);for(const detail of r.refinements||[])draw(detail,detailLayer);draw(r.local_coverage,near);for(const link of r.links||[]){if(link.state==='fail')continue;const color=link.state==='pass'?'#008F55':'#64748B';L.polyline([point,[link.lat,link.lon]],{color,dashArray:'5 4'}).bindPopup(document.createTextNode(link.name+' · '+(link.state==='pass'?'Likely connection':'Uncertain'))).addTo(linkLayer);}const result=r.local_coverage||r.coverage;const box=$('manualSiteResults');
   const line=value=>{const p=document.createElement('p');p.textContent=value;box.append(p);};
   const km=n=>Number.isFinite(n)?(n/1e6).toFixed(2)+' km²':'Uncertain';
   if(result){line('New coverage within about 5 km: '+km(result.definite_modelled_additional_local_area_m2));line('Improved reception within about 5 km: '+km(result.signal_improvement_overlap_area_m2));const b=result.candidate_backhaul||{};const target=r.network.selected_repeaters.find(x=>x.public_key===b.preferred_repeater_id);line('Network connection: '+(b.state==='pass'?'Likely'+(target?' — '+target.name:''):b.state==='fail'?'Unlikely':'Uncertain'));}
   for(const link of r.links||[])line(link.name+': '+(link.state==='pass'?'Likely connection':link.state==='fail'?'Unlikely connection':'Uncertain'));
   line('Suggested local height: '+(r.recommended_height?r.recommended_height+' m':'Uncertain'));for(const h of r.heights)line(h.height+' m: '+(h.complete?km(h.improvement_area_m2):'Incomplete')+' · '+h.backhaul);
   text('manualSiteDiagnostics',JSON.stringify({note:r.extent_note,calibration:r.calibration,network:r.network,links:r.links,work:r.terrain_work_units,local_limits:r.local_coverage?.computation_limits,wide_limits:r.coverage?.computation_limits,refinement_limits:r.refinements?.map(x=>x.computation_limits)},null,2));
   const notices=[...new Set([r.coverage,r.local_coverage,...(r.refinements||[])].map(meshcoreRfAssessmentNotice).filter(Boolean))];
   const complete=r.coverage?.status==='available'&&r.local_coverage?.status==='available';
   text('manualSiteStatus',heatStatus+(complete?'Repeater comparison ready.':'The comparison with existing repeaters is only partly complete'+(notices.length?': '+notices.join('; '):'')+'.'));
   if(!heat&&map.getZoom()<10)map.setView(point,10);
  }catch(e){if(token===generation)text('manualSiteStatus',heatStatus+'Repeater comparison failed: '+e.message);}finally{busy=false;if(token===generation)assessed=true;$('manualSiteRun').disabled=!point;}
 };
})();
