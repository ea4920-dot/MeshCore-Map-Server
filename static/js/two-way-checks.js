'use strict';
// Active wardriving: a ring wherever a driver asked "which repeaters can hear me?".
// Rings, not discs, so the reception dots underneath stay readable.
(()=>{
 const KINDS={
  two_way:['#00E599','Two-way'],
  heard_only:['#38BDF8','Heard only'],
  no_answer:['#7C3AED','Asked, no answer'],
  likely_dead:['#EF4444','Likely dead spot'],
 };
 const layer=L.featureGroup(),box=$('twoWayLayer'),key=$('twoWayKey'),note=$('twoWayNote');
 let run=0;
 for(const [tint,label] of Object.values(KINDS)){
  const item=document.createElement('span'),ring=document.createElement('i');
  ring.style.borderColor=tint;item.append(ring,label);key.appendChild(item);
 }
 function popup(square){
  const heardBy=square.repeaters.map(r=>'<br>'+escapeHTML(r.name)+' heard the driver at '+Number(r.uplink_snr).toFixed(1)+' dB');
  return '<strong>'+KINDS[square.status][1]+'</strong><br>Asked '+Number(square.asked)+
   (square.asked===1?' time':' times')+', answered '+Number(square.answered)+heardBy.join('')+
   (square.answered?'':'<br>No answer is not proof: repeaters can be hidden, busy or on old firmware.');
 }
 async function show(){
  const version=++run;layer.clearLayers();key.hidden=!box.checked;note.textContent='';
  if(!box.checked){map.removeLayer(layer);return}
  note.textContent='Loading two-way checks…';
  try{
   const response=await fetch('/api/probes',{cache:'no-store'});
   if(!response.ok)throw Error('HTTP '+response.status);
   const {squares}=await response.json();if(version!==run)return;
   for(const square of squares){
    if(!KINDS[square.status])continue;
    const ring=L.circleMarker([square.lat,square.lon],{radius:9,weight:3,color:KINDS[square.status][0],fill:true,fillOpacity:0,renderer:canvas});
    ring.popupText=()=>popup(square);layer.addLayer(ring);
   }
   layer.addTo(map);
   note.textContent=squares.length?squares.length+(squares.length===1?' place':' places')+' checked, all drives and dates':'No active drives yet.';
  }catch(error){if(version===run)note.textContent='Two-way checks unavailable: '+error.message}
 }
 layer.on('click',openReception);
 box.onchange=show;
})();
