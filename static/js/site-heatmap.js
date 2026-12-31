'use strict';
// Draws predicted signal strength as one smooth picture. Decibels are blended
// first and coloured second, so colour edges follow the signal, not the grid.
(()=>{
 const STOPS=[[-125,[220,38,38]],[-115,[249,115,22]],[-105,[250,204,21]],[-90,[34,197,94]],[-75,[4,120,87]]];
 const EDGE_FADE_DB=2,PIXELS=1000,SPECK_CELLS=40,DEFAULT_STRENGTH=45;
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
 // Remove islands and holes too small to matter from the outline.
 function despeckle(values,n,line){
  // The area around the site itself always counts, however small it is.
  const seen=new Uint8Array(values.length),middle=(n*n-1)/2;
  for(let start=0;start<values.length;start++){
   if(seen[start]||values[start]!==values[start])continue;
   const inside=values[start]>=line,group=[start];seen[start]=1;
   for(let k=0;k<group.length;k++){
    const i=group[k],c=i%n;
    for(const j of [c?i-1:-1,c<n-1?i+1:-1,i-n,i+n])if(j>=0&&j<values.length&&!seen[j]&&values[j]===values[j]&&(values[j]>=line)===inside){seen[j]=1;group.push(j)}
   }
   const atSite=inside&&group.some(i=>Math.hypot(i%n-middle%n,Math.floor(i/n)-Math.floor(middle/n))<=2);
   if(group.length<SPECK_CELLS&&!atSite)for(const i of group)values[i]=inside?line-.5:line+.5;
  }
  return values;
 }
 // Terrain only: the line keeps a reserve for obstacles the model cannot see.
 // Site types: obstacles are already in the measured loss, so the line is where
 // signal is about as likely as not.
 // The planner lowers the values first and draws the line at good signal.
 function limits(data,type){
  if(Number.isFinite(data.line_dbm))return {edge:data.sensitivity_dbm,line:data.line_dbm,adjusted:true};
  const basis=data.site_types?.[type],edge=data.sensitivity_dbm;
  return {edge,line:basis?edge+basis.extra_loss_db:edge+data.reliability_reserve_db,adjusted:Boolean(basis)};
 }
 // The edge of coverage as short lines (marching squares). A picture of the line
 // would get thicker as the map is zoomed in.
 function edges(data,grid,type){
  const {line}=limits(data,type),n=data.size,b=data.bounds,v=despeckle(smooth(grid,n),n,line),out=[];
  const inside=(r,c)=>Math.hypot(1-2*r/(n-1),2*c/(n-1)-1)<=1;
  const at=(r,c)=>[b.north-(b.north-b.south)*r/(n-1),b.west+(b.east-b.west)*c/(n-1)];
  for(let r=0;r<n-1;r++)for(let c=0;c<n-1;c++){
   const corners=[[r,c],[r,c+1],[r+1,c+1],[r+1,c]],cuts=[];
   if(!corners.every(([y,x])=>inside(y,x)&&v[y*n+x]===v[y*n+x]))continue;
   corners.forEach(([y1,x1],k)=>{
    const [y2,x2]=corners[(k+1)%4],p=v[y1*n+x1],q=v[y2*n+x2];
    if((p>=line)===(q>=line))return;
    const t=(line-p)/(q-p);cuts.push(at(y1+(y2-y1)*t,x1+(x2-x1)*t));
   });
   for(let k=0;k+1<cuts.length;k+=2)out.push([cuts[k],cuts[k+1]]);
  }
  return out;
 }
 function paint(data,grid,type){
  const {edge}=limits(data,type),n=data.size,b=data.bounds;
  const canvas=document.createElement('canvas');canvas.width=canvas.height=PIXELS;
  const context=canvas.getContext('2d'),image=context.createImageData(PIXELS,PIXELS);
  const top=mercator(b.north),span=mercator(b.south)-top;
  for(let y=0;y<PIXELS;y++){
   // Leaflet stretches the picture in Web Mercator; the grid is even in latitude.
   const lat=inverse(top+span*(y+.5)/PIXELS),row=(b.north-lat)/(b.north-b.south)*(n-1),north=1-2*row/(n-1);
   for(let x=0;x<PIXELS;x++){
    const col=(x+.5)/PIXELS*(n-1),o=(y*PIXELS+x)*4;
    if(Math.hypot(north,2*col/(n-1)-1)>1)continue;
    const v=sample(grid,n,row,col);
    // The full terrain-only picture is the same for every site type.
    if(v>=edge){const [r,g,bl]=colour(v);image.data[o]=r;image.data[o+1]=g;image.data[o+2]=bl;image.data[o+3]=Math.round(255*Math.min(1,.45+(v-edge)/EDGE_FADE_DB))}
    else if(v!==v&&(x+y)%14<3){image.data[o]=71;image.data[o+1]=85;image.data[o+2]=105;image.data[o+3]=200}
   }
  }
  context.putImageData(image,0,0);
  return canvas.toDataURL();
 }
 // Colours multiply with the map below, so roads and names stay readable.
 let strength=DEFAULT_STRENGTH;
 try{const saved=Number(localStorage.getItem('coverageStrength'));if(saved>=10&&saved<=100)strength=saved}catch{/* Storage is optional. */}
 const panes=new Set(),sliders=new Set();
 function pane(map){
  let node=map.getPane('coverageColours');
  if(!node){node=map.createPane('coverageColours');node.style.zIndex=250;node.style.mixBlendMode='multiply';node.style.pointerEvents='none';panes.add(node)}
  node.style.opacity=strength/100;return 'coverageColours';
 }
 function strengthSlider(input){
  sliders.add(input);input.value=strength;
  input.addEventListener('input',()=>{
   strength=Number(input.value);for(const node of panes)node.style.opacity=strength/100;for(const other of sliders)other.value=strength;
   try{localStorage.setItem('coverageStrength',String(strength))}catch{/* Storage is optional. */}
  });
 }
 function overlay(map,data,grid,type){
  const b=data.bounds,box=[[b.south,b.west],[b.north,b.east]],line=edges(data,grid,type);
  // The line is separate from the colours, so fading them leaves it readable. The
  // light edge keeps the dark line readable over both map and colour.
  const stroke=(color,weight,opacity)=>L.polyline(line,{color,weight,opacity,smoothFactor:0,interactive:false});
  return L.layerGroup([L.imageOverlay(paint(data,grid,type),box,{interactive:false,pane:pane(map)}),stroke('#fff',2.5,.6),stroke('#111827',1,1)]).addTo(map);
 }
 function summary(data,grid,type){
  const {edge,line,adjusted}=limits(data,type),n=data.size,b=data.bounds,cell=(2*data.radius_km/(n-1))**2;
  let inside=0,total=0,circle=0,missing=0;const rows=[],cols=[];
  for(let i=0;i<grid.length;i++){
   const r=Math.floor(i/n),c=i%n,v=grid[i];
   if(Math.hypot(1-2*r/(n-1),2*c/(n-1)-1)>1)continue;
   circle++;if(v!==v)missing++;
   if(v>=line)inside++;
   if(v>=edge){total++;rows.push(r);cols.push(c)}
  }
  // Frame nearly all coverage; a few far specks should not shrink the view.
  cols.sort((x,y)=>x-y);
  const at=(list,q)=>list[Math.round(q*(list.length-1))]/(n-1);
  const view=total?[[b.north-(b.north-b.south)*at(rows,.99),b.west+(b.east-b.west)*at(cols,.01)],[b.north-(b.north-b.south)*at(rows,.01),b.west+(b.east-b.west)*at(cols,.99)]]:null;
  return {inside_km2:inside*cell,total_km2:total*cell,missing_share:missing/circle,view,adjusted};
 }
 // Realistic copy: every value reduced by the loss measured on real drives.
 function reduced(data,grid,lossDb,lineDbm){return {data:{...data,line_dbm:lineDbm},grid:grid.map(v=>v-lossDb)}}
 function legend(adjusted,missing,label){
  const control=L.control({position:'bottomleft'});
  control.onAdd=()=>{
   const box=L.DomUtil.create('div','site-legend');
   const low=STOPS[0][0],high=STOPS[STOPS.length-1][0];
   const ramp=STOPS.map(([v,c])=>`rgb(${c}) ${Math.round((v-low)/(high-low)*100)}%`).join(',');
   box.innerHTML='<i style="background:linear-gradient(90deg,'+ramp+')"></i>'
    +'<span><em>Edge</em><em>Weak</em><em>Good</em><em>Strong</em></span><small><u></u>'+(label||(adjusted?'Likely reach':'Dependable'))+'</small>'
    +(missing?'<small><s></s>No terrain data</small>':'');
   return box;
  };
  return control;
 }
 window.siteHeatmap={decode,overlay,reduced,strengthSlider,summary,legend,colour};
})();
