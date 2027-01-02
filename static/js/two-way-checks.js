'use strict';
// Active wardriving: a pin wherever a driver asked "which repeaters can hear me?".
// Each kind has its own symbol as well as colour, and stands above its place so
// the reception dots underneath stay readable.
(()=>{
 const KINDS={
  no_answer:['#7C3AED','Asked, no answer','No reply and no packets heard, but only asked once or twice here.'],
  heard_only:['#38BDF8','Heard only','No reply, but packets have been heard here.'],
  // The number of tries is DEAD_AFTER_UNANSWERED in active_probes.py
  likely_dead:['#EF4444','Likely dead spot','No reply in 3 or more tries here, and no packets heard.'],
  two_way:['#00E599','Two-way','A repeater replied.'],
 }; // drawn in this order, so the rarest and most useful end up on top
 const KEY_ORDER=['two_way','heard_only','no_answer','likely_dead'];
 const R=9,TAIL=7,WIDTH=2*R+4,HEIGHT=2*R+TAIL+4,SPACING_PX=14;
 const layer=L.featureGroup(),box=$('twoWayLayer'),key=$('twoWayKey'),note=$('twoWayNote');
 const hidden=new Set(),counts={},images=new Map();
 let run=0,places=[];

 function drawPin(kind){
  const tint=KINDS[kind][0],open=kind==='no_answer',scale=3,image=document.createElement('canvas');
  image.width=WIDTH*scale;image.height=HEIGHT*scale;
  const pen=image.getContext('2d'),x=WIDTH/2,y=R+2;
  pen.scale(scale,scale);pen.lineJoin=pen.lineCap='round';
  pen.beginPath();pen.arc(x,y,R,.75*Math.PI,.25*Math.PI);pen.lineTo(x,y+R+TAIL);pen.closePath();
  pen.lineWidth=3.5;pen.strokeStyle='#101820';pen.stroke();
  pen.fillStyle=open?'#FFFFFF':tint;pen.fill();
  if(open){pen.lineWidth=2;pen.strokeStyle=tint;pen.stroke()}
  const ink=open?tint:kind==='likely_dead'?'#FFFFFF':'#101820';
  pen.strokeStyle=pen.fillStyle=ink;pen.lineWidth=2;
  const arrow=(ax,up)=>{
   const tip=up?y-5:y+5,back=up?2.8:-2.8;
   pen.beginPath();pen.moveTo(ax,up?y+5:y-5);pen.lineTo(ax,tip);
   pen.moveTo(ax-2.6,tip+back);pen.lineTo(ax,tip);pen.lineTo(ax+2.6,tip+back);pen.stroke();
  };
  if(kind==='two_way'){arrow(x-3.4,true);arrow(x+3.4,false)}
  else if(kind==='heard_only')arrow(x,false);
  else if(kind==='likely_dead'){
   pen.lineWidth=2.6;pen.beginPath();pen.moveTo(x-3.6,y-3.6);pen.lineTo(x+3.6,y+3.6);pen.moveTo(x+3.6,y-3.6);pen.lineTo(x-3.6,y+3.6);pen.stroke();
  }else{pen.font='800 13px system-ui, sans-serif';pen.textAlign='center';pen.textBaseline='middle';pen.fillText('?',x,y+.8)}
  return image;
 }
 for(const kind of KEY_ORDER)images.set(kind,drawPin(kind));

 // Drawn and tapped as a pin whose point is the place itself.
 const Pin=L.CircleMarker.extend({
  _updateBounds(){
   const p=this._point;
   this._pxBounds=new L.Bounds(p.subtract([WIDTH/2+1,HEIGHT+1]),p.add([WIDTH/2+1,3]));
  },
  _updatePath(){
   const {_ctx:pen,_drawing:drawing}=this._renderer;if(!drawing||this._empty())return;
   pen.globalAlpha=1;pen.drawImage(images.get(this.options.kind),this._point.x-WIDTH/2,this._point.y-HEIGHT+2,WIDTH,HEIGHT);
  },
  _containsPoint(at){return at.distanceTo(this._point.subtract([0,R+TAIL]))<=R+3},
 });

 // The key also switches each kind on and off.
 for(const kind of KEY_ORDER){
  const [,label,meaning]=KINDS[kind];
  const item=document.createElement('button'),text=document.createElement('span'),image=images.get(kind).cloneNode();
  const name=document.createElement('b'),count=document.createElement('em'),why=document.createElement('small');
  image.getContext('2d').drawImage(images.get(kind),0,0);
  item.type='button';item.setAttribute('aria-pressed','true');item.title='Show or hide';
  name.textContent=label;why.textContent=meaning;counts[kind]=count;
  text.append(name,count,why);item.append(image,text);key.appendChild(item);
  item.onclick=()=>{
   if(!hidden.delete(kind))hidden.add(kind);
   item.setAttribute('aria-pressed',String(!hidden.has(kind)));draw();
  };
 }
 const about=document.createElement('p');
 about.textContent='Tap a kind to hide or show it. Each pin is a spot about 100 m wide. A car passing through usually asks there only once, so a dead stretch of road can stay purple.';
 key.appendChild(about);

 function popup(square,more){
  const heardBy=square.repeaters.map(r=>'<br>'+escapeHTML(r.name)+' heard the driver at '+Number(r.uplink_snr).toFixed(1)+' dB');
  return '<strong>'+KINDS[square.status][1]+'</strong><br>'+KINDS[square.status][2]+'<br>Asked '+Number(square.asked)+
   (square.asked===1?' time':' times')+', answered '+Number(square.answered)+heardBy.join('')+
   (square.answered?'':'<br>No answer is not proof: repeaters can be hidden, busy or on old firmware.')+
   (more?'<br>'+more+' more like this close by. Zoom in to see '+(more===1?'it.':'them.'):'');
 }
 function draw(){
  layer.clearLayers();
  for(const kind of Object.keys(KINDS)){
   if(hidden.has(kind))continue;
   // Zoomed out, pins of one kind that would sit on top of each other share one.
   const pins=[];
   for(const square of places){
    if(square.status!==kind)continue;
    const at=map.project([square.lat,square.lon]),same=pins.find(p=>p.at.distanceTo(at)<SPACING_PX);
    if(same)same.more++;else pins.push({at,square,more:0});
   }
   for(const pin of pins){
    const marker=new Pin([pin.square.lat,pin.square.lon],{radius:R,kind,renderer:canvas});
    marker.popupText=()=>popup(pin.square,pin.more);layer.addLayer(marker);
   }
  }
 }
 async function show(){
  const version=++run;places=[];layer.clearLayers();key.hidden=!box.checked;note.textContent='';
  for(const count of Object.values(counts))count.textContent='';
  if(!box.checked){map.removeLayer(layer);return}
  note.textContent='Loading two-way checks…';
  // The same drive and period as the reception dots
  const drive=$('session').value,period=$('coveragePeriod'),query=new URLSearchParams({period:period.value});
  if(drive)query.set('session',drive);
  const scope=(drive?'this drive only':'all drives')+', '+period.selectedOptions[0].textContent.toLowerCase();
  try{
   const response=await fetch('/api/probes?'+query,{cache:'no-store'});
   if(!response.ok)throw Error('HTTP '+response.status);
   const {squares}=await response.json();if(version!==run)return;
   places=squares.filter(square=>KINDS[square.status]);
   for(const kind of KEY_ORDER)counts[kind].textContent=places.filter(square=>square.status===kind).length;
   draw();layer.addTo(map);
   note.textContent=places.length?places.length+(places.length===1?' place':' places')+' checked: '+scope+'.':
    'No checks to show: '+scope+'. Checks are only made with Active on.';
  }catch(error){if(version===run)note.textContent='Two-way checks unavailable: '+error.message}
 }
 layer.on('click',openReception);
 box.onchange=show;
 $('session').addEventListener('change',show);
 $('coveragePeriod').addEventListener('change',show);
 map.on('zoomend',()=>{if(box.checked)draw()});
})();
