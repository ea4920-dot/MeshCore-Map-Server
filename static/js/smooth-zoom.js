'use strict';
// Smooth movement for every map on the page. Load after Leaflet and before the maps.
// It feels the same as the live mesh map on kingnode.uk (src/scripts/live-mesh-map.ts there):
// the map follows the wheel, stops exactly where you leave it, and glides after a flick.
// Keep the numbers below in step with that file.
(()=>{
 // Phones and iPads send these too, but Leaflet already handles their pinches.
 const MAC_GESTURES='ongesturechange' in window&&!navigator.maxTouchPoints;
 const LEVELS_PER_PX=.0032,PINCH_LEVELS_PER_PX=.0085,MAX_STEP=.85,ZOOM_EASE_MS=55;
 const GLIDE_MS=180,GLIDE_FROM=.08,GLIDE_MAX=2.5,GLIDE_STOP=.015,FLICK_WITHIN_MS=80; // speeds in pixels per ms
 // zoomSnap 0: rest at any zoom, not only whole levels.
 L.Map.mergeOptions({zoomSnap:0});
 // Keep loading map pictures while moving, on phones too, so the edges do not stay empty.
 L.GridLayer.mergeOptions({updateWhenIdle:false});
 const calm=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
 L.Map.mergeOptions({scrollWheelZoom:false,inertia:false,smoothMovement:true,...(calm?{zoomAnimation:false}:{})});

 const SmoothMovement=L.Handler.extend({
  addHooks(){this._listen('on')},
  removeHooks(){this.halt();this._listen('off')},
  _listen(how){
   const map=this._map,box=map.getContainer();
   L.DomEvent[how](box,'wheel',this._onWheel,this);
   L.DomEvent[how](box,'pointerdown',this.halt,this); // pressing the map stops it
   // Safari on a Mac reports trackpad pinches as its own gesture events.
   if(MAC_GESTURES)L.DomEvent[how](box,'gesturestart gesturechange',this._onGesture,this);
   map[how]({dragstart:this._onDragStart,drag:this._onDrag,dragend:this._onDragEnd},this);
  },
  // Something else is moving the map: a press, a button or a new view.
  halt(){
   if(!this._moving)return;
   const zooming=this._moving==='zoom';
   cancelAnimationFrame(this._frame);this._moving=null;this._map._moveEnd(zooming);
  },
  _start(kind,step){
   this._map._stop();this._map._moveStart(kind==='zoom',false);
   this._moving=kind;let last=performance.now();
   const frame=()=>{
    const now=performance.now(),gap=Math.min(48,Math.max(4,now-last));last=now;
    if(step.call(this,gap))this._frame=requestAnimationFrame(frame);else this.halt();
   };
   this._frame=requestAnimationFrame(frame);
  },

  _onWheel(e){
   L.DomEvent.stop(e);
   const px=e.deltaY*(e.deltaMode===1?28:e.deltaMode===2?200:1);
   const step=Math.max(-MAX_STEP,Math.min(MAX_STEP,-px*(e.ctrlKey?PINCH_LEVELS_PER_PX:LEVELS_PER_PX)));
   if(Math.abs(step)<.001)return;
   this._zoomTo((this._moving==='zoom'?this._target:this._map.getZoom())+step,this._map.mouseEventToContainerPoint(e));
  },
  _onGesture(e){
   L.DomEvent.stop(e);
   if(e.type==='gesturestart')this._gestureZoom=this._map.getZoom();
   else if(e.scale>0)this._zoomTo(this._gestureZoom+Math.log2(e.scale),this._map.mouseEventToContainerPoint(e));
  },
  _zoomTo(zoom,point){
   const map=this._map;zoom=Math.max(map.getMinZoom(),Math.min(map.getMaxZoom(),zoom));
   const zooming=this._moving==='zoom';
   if(!zooming&&zoom===map.getZoom())return;
   if(!zooming)this._start('zoom',this._zoomStep);
   this._target=zoom;
   // Keep the place under the pointer where it is.
   if(!zooming||this._point.distanceTo(point)>2){this._point=point;this._anchor=map.containerPointToLatLng(point)}
  },
  _zoomStep(gap){
   const map=this._map;let zoom=map.getZoom();
   zoom+=(this._target-zoom)*(calm?1:1-Math.exp(-gap/ZOOM_EASE_MS));
   const done=Math.abs(this._target-zoom)<.0015;if(done)zoom=this._target;
   let centre=map.unproject(map.project(this._anchor,zoom).subtract(this._point.subtract(map.getSize().divideBy(2))),zoom);
   // Stop at the edge of a limited map, rather than passing it and springing back.
   if(map.options.maxBounds)centre=map._limitCenter(centre,zoom,map.options.maxBounds);
   map._move(centre,zoom,done?undefined:{pinch:true,round:false});
   return !done;
  },

  _onDragStart(){this._speed=L.point(0,0);this._at=L.DomUtil.getPosition(this._map.getPane('mapPane'));this._when=performance.now()},
  _onDrag(){
   const at=L.DomUtil.getPosition(this._map.getPane('mapPane')),now=performance.now();
   const speed=at.subtract(this._at).divideBy(Math.max(1,now-this._when));
   this._speed=this._speed.multiplyBy(.55).add(speed.multiplyBy(.45));this._at=at;this._when=now;
  },
  _onDragEnd(){
   const speed=this._speed;
   if(calm||!speed||performance.now()-this._when>FLICK_WITHIN_MS||Math.hypot(speed.x,speed.y)<=GLIDE_FROM)return;
   const cap=n=>Math.max(-GLIDE_MAX,Math.min(GLIDE_MAX,n));
   this._speed=L.point(cap(speed.x),cap(speed.y));
   // Leaflet finishes the drag after this event, so start gliding once it has.
   queueMicrotask(()=>{if(!this._moving&&!this._map.dragging.moving())this._start('glide',this._glideStep)});
  },
  _glideStep(gap){
   const map=this._map,speed=this._speed;
   map._rawPanBy(map._limitOffset(speed.multiplyBy(-gap),map.options.maxBounds));map.fire('move');
   this._speed=speed.multiplyBy(Math.exp(-gap/GLIDE_MS));
   return Math.hypot(this._speed.x,this._speed.y)>GLIDE_STOP;
  }
 });
 // Leaflet stretches the dots while zooming and pops them back to size at the end.
 // Redraw them each frame instead, so they stay one size.
 L.Canvas.include({_onZoom(){for(const id in this._layers)this._layers[id]._project();this._update()}});
 L.Map.addInitHook('addHandler','smoothMovement',SmoothMovement);
 const stop=L.Map.prototype._stop;
 L.Map.include({_stop(){this.smoothMovement?.halt();return stop.call(this)}});
})();
