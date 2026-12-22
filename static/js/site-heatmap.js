'use strict';
// Draws predicted signal strength as one smooth picture. Decibels are blended
// first and coloured second, so colour edges follow the signal, not the grid.
(()=>{
 const STOPS=[[-125,[220,38,38]],[-115,[249,115,22]],[-105,[250,204,21]],[-90,[34,197,94]],[-75,[4,120,87]]];
 const ALPHA=150,PALE=.38,EDGE_FADE_DB=2,PIXELS=720;
 function decode(data){
  const raw=atob(data.values),view=new DataView(new ArrayBuffer(raw.length));
  for(let i=0;i<raw.length;i++)view.setUint8(i,raw.charCodeAt(i));
  const grid=new Float32Array(raw.length/2);
  for(let i=0;i<grid.length;i++){const v=view.getInt16(i*2,true);grid[i]=v===data.missing_value?NaN:v/10}
  return grid;
 }
 function colour(dbm){
  if(dbm<=STOPS[0][0])return STOPS[0][1];
  for(let i=1;i<STOPS.length;i++)if(dbm<=STOPS[i][0]){
   const [a,from]=STOPS[i-1],[b,to]=STOPS[i],t=(dbm-a)/(b-a);
   return from.map((c,k)=>Math.round(c+(to[k]-c)*t));
  }
  return STOPS[STOPS.length-1][1];
 }
 const mercator=lat=>Math.log(Math.tan(Math.PI/4+lat*Math.PI/360));
 const inverse=y=>(2*Math.atan(Math.exp(y))-Math.PI/2)*180/Math.PI;
 function sample(grid,n,row,col){
  const r=Math.min(n-2,Math.floor(row)),c=Math.min(n-2,Math.floor(col)),y=row-r,x=col-c,i=r*n+c;
  return (grid[i]*(1-x)+grid[i+1]*x)*(1-y)+(grid[i+n]*(1-x)+grid[i+n+1]*x)*y;
 }
 // Averaged copy for the outline only, so it traces areas rather than specks.
 function smooth(grid,n){
  const out=new Float32Array(grid.length);
  for(let r=0;r<n;r++)for(let c=0;c<n;c++){
   let sum=0,count=0;
   for(let y=Math.max(0,r-2);y<=Math.min(n-1,r+2);y++)for(let x=Math.max(0,c-2);x<=Math.min(n-1,c+2);x++){const v=grid[y*n+x];if(v===v){sum+=v;count++}}
   out[r*n+c]=count?sum/count:NaN;
  }
  return out;
 }
 function limits(data,type){
  const extra=data.site_types?.[type]?.extra_loss_db||0;
  return {extra,edge:data.sensitivity_dbm,dependable:data.sensitivity_dbm+data.reliability_reserve_db};
 }
 function paint(data,grid,type){
  const {extra,edge,dependable}=limits(data,type),n=data.size,b=data.bounds;
  const canvas=document.createElement('canvas');canvas.width=canvas.height=PIXELS;
  const context=canvas.getContext('2d'),image=context.createImageData(PIXELS,PIXELS);
  const top=mercator(b.north),span=mercator(b.south)-top,field=new Float32Array(PIXELS*PIXELS),outline=new Float32Array(PIXELS*PIXELS),smoothed=smooth(grid,n);
  for(let y=0;y<PIXELS;y++){
   // Leaflet stretches the picture in Web Mercator; the grid is even in latitude.
   const lat=inverse(top+span*(y+.5)/PIXELS),row=(b.north-lat)/(b.north-b.south)*(n-1);
   const north=1-2*row/(n-1);
   for(let x=0;x<PIXELS;x++){
    const col=(x+.5)/PIXELS*(n-1),i=y*PIXELS+x,within=Math.hypot(north,2*col/(n-1)-1)<=1;
    field[i]=within?sample(grid,n,row,col)-extra:NaN;outline[i]=within?sample(smoothed,n,row,col)-extra:NaN;
   }
  }
  for(let i=0;i<field.length;i++){
   const v=field[i],o=i*4;if(v!==v||v+extra<edge)continue;
   // Always colour the full terrain-only reach. A site type only pales the
   // parts it probably would not reach, and moves the dependable outline.
   const full=v+extra,strength=v>=edge?1:PALE;
   const inside=outline[i]>=dependable,right=outline[i+1],below=outline[i+PIXELS];
   const line=(right===right&&(right>=dependable)!==inside)||(below===below&&(below>=dependable)!==inside);
   const [r,g,bl]=line?[17,24,39]:colour(full);
   image.data[o]=r;image.data[o+1]=g;image.data[o+2]=bl;
   image.data[o+3]=line?210:Math.round(ALPHA*strength*Math.min(1,.35+(full-edge)/EDGE_FADE_DB));
  }
  context.putImageData(image,0,0);return canvas.toDataURL();
 }
 function summary(data,grid,type){
  const {extra,edge,dependable}=limits(data,type),n=data.size,cell=(2*data.radius_km/(n-1))**2;
  let good=0,weak=0;
  for(let i=0;i<grid.length;i++){
   if(Math.hypot(1-2*Math.floor(i/n)/(n-1),2*(i%n)/(n-1)-1)>1)continue;
   const v=grid[i]-extra;if(v>=dependable)good++;else if(v>=edge)weak++}
  return {dependable_km2:good*cell,weak_km2:weak*cell};
 }
 function legend(paled){
  const control=L.control({position:'bottomleft'});
  control.onAdd=()=>{
   const box=L.DomUtil.create('div','site-legend');
   const low=STOPS[0][0],high=STOPS[STOPS.length-1][0];
   const ramp=STOPS.map(([v,c])=>`rgb(${c}) ${Math.round((v-low)/(high-low)*100)}%`).join(',');
   box.innerHTML='<b>Predicted signal</b><i style="background:linear-gradient(90deg,'+ramp+')"></i>'
    +'<span><em>Edge</em><em>Weak</em><em>Good</em><em>Strong</em></span><small><u></u>Dependable inside this line</small>'
    +(paled?'<small><s></s>Paler: probably out of reach</small>':'');
   return box;
  };
  return control;
 }
 window.siteHeatmap={decode,paint,summary,legend,colour};
})();
