
'use strict';
// Smooth movement for every map on the page. Load after Leaflet and before the maps.
// Leaflet zooms the mouse wheel and trackpad in separate whole-level jumps. Here the
// map follows the wheel continuously, then settles on a whole level so street names
// stay sharp. Pinching on a phone already works this way.
(()=>{
 // Phones and iPads send these too, but Leaflet already handles their pinches.
 const MAC_GESTURES='ongesturechange' in window&&!navigator.maxTouchPoints;
 const LEVELS_PER_PX=1/140,PINCH_LEVELS_PER_PX=1/70,SETTLE_MS=160,EASE_MS=70;
 // Wheels differ a lot in how far one notch scrolls, so lean towards the way it is going.
 const WHEEL_LEAN=.25;
 // Keep loading map pictures while moving, on phones too, so the edges do not stay empty.
 L.GridLayer.mergeOptions({updateWhenIdle:false});
 if(window.matchMedia('(prefers-reduced-motion: reduce)').matches){
  L.Map.mergeOptions({inertia:false,zoomAnimation:false});return; // Leaflet's plain wheel steps
 }
 L.Map.mergeOptions({scrollWheelZoom:false,smoothWheelZoom:true,easeLinearity:.5,inertiaDeceleration:1400,inertiaMaxSpeed:1000});

 const SmoothWheelZoom=L.Handler.extend({
  addHooks(){
   const box=this._map.getContainer();
   L.DomEvent.on(box,'wheel',this._onWheel,this);
   L.DomEvent.on(window,'pointerup pointercancel',this._onRelease,this);
   // Safari on a Mac reports trackpad pinches as its own gesture events.
   if(MAC_GESTURES)L.DomEvent.on(box,'gesturestart gesturechange',this._onGesture,this);
  },
  removeHooks(){
   const box=this._map.getContainer();this.halt();
   L.DomEvent.off(box,'wheel',this._onWheel,this);
   L.DomEvent.off(window,'pointerup pointercancel',this._onRelease,this);
   if(MAC_GESTURES)L.DomEvent.off(box,'gesturestart gesturechange',this._onGesture,this);
  },
  _onWheel(e){
   L.DomEvent.stop(e);
   const px=e.deltaY*(e.deltaMode===1?33:e.deltaMode===2?300:1);
   const step=Math.max(-3,Math.min(3,-px*(e.ctrlKey?PINCH_LEVELS_PER_PX:LEVELS_PER_PX)));
   if(step)this._zoomTo((this._active?this._target:this._map.getZoom())+step,this._map.mouseEventToContainerPoint(e),e.ctrlKey?0:WHEEL_LEAN);
  },
  _onGesture(e){
   L.DomEvent.stop(e);
   if(e.type==='gesturestart')this._gestureZoom=this._map.getZoom();
   else if(e.scale>0)this._zoomTo(this._gestureZoom+Math.log2(e.scale),this._map.mouseEventToContainerPoint(e));
  },
  _zoomTo(zoom,point,lean=0){
   const map=this._map;this._held=false;
   const same=this._active&&this._point.distanceTo(point)<2;
   if(!this._active){
    map._stop();map._moveStart(true,false);
    this._active=true;this._settled=false;this._start=Math.round(map.getZoom());this._last=performance.now();
    this._frame=requestAnimationFrame(()=>this._step());
   }
   else if(this._settled)this._start=this._target; // a new scroll, not more of the last one
   this._settled=false;this._lean=lean;
   this._target=Math.max(map.getMinZoom(),Math.min(map.getMaxZoom(),zoom));
   this._wheelAt=performance.now();
   if(!same){this._point=point;this._anchor=map.containerPointToLatLng(point)}
  },
  // The whole level to rest on: the nearest one, but always at least one step.
  _restingZoom(){
   const moved=this._target-this._start,way=Math.sign(moved);
   let zoom=Math.round(this._target+way*this._lean);
   if(zoom===this._start&&Math.abs(moved)>.02)zoom+=way;
   return Math.max(this._map.getMinZoom(),Math.min(this._map.getMaxZoom(),zoom));
  },
  _step(){
   const map=this._map,now=performance.now(),gap=Math.min(50,now-this._last);this._last=now;
   if(!this._settled&&now-this._wheelAt>SETTLE_MS){this._target=this._restingZoom();this._settled=true}
   let zoom=map.getZoom();zoom+=(this._target-zoom)*(1-Math.exp(-gap/EASE_MS));
   const done=this._settled&&Math.abs(this._target-zoom)<.004;if(done)zoom=this._target;
   // Keep the place under the pointer where it is.
   const centre=map.unproject(map.project(this._anchor,zoom).subtract(this._point.subtract(map.getSize().divideBy(2))),zoom);
   if(done){this._active=false;map._move(centre,zoom);map._moveEnd(true);return}
   map._move(centre,zoom,{pinch:true,round:false});
   this._frame=requestAnimationFrame(()=>this._step());
  },
  // Something else is moving the map: a drag, a button or a new view.
  halt(){
   if(!this._active)return;
   cancelAnimationFrame(this._frame);this._active=false;this._held=true;this._map._moveEnd(true);
  },
  // Pressing the map part way through a zoom holds it there; finish once it is let go.
  _onRelease(){
   const map=this._map,held=this._held;this._held=false;
   if(!held||this._active||Number.isInteger(map.getZoom())||map._animatingZoom)return;
   const target=this._restingZoom();
   this._zoomTo(target,map.getSize().divideBy(2));this._settled=true;
  }
 });
 L.Map.addInitHook('addHandler','smoothWheelZoom',SmoothWheelZoom);
 const stop=L.Map.prototype._stop;
 L.Map.include({_stop(){this.smoothWheelZoom?.halt();return stop.call(this)}});
})();
