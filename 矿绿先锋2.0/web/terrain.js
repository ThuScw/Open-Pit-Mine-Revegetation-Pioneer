import {regions,drawZones,drawGrids} from './regions.js';
import {mineImagePoint} from './mine-basemap.js';
// Offline WebGL terrain renderer. Geometry and texture come from archived public data.
const multiply=(a,b)=>{const r=new Float32Array(16);for(let c=0;c<4;c++)for(let y=0;y<4;y++)for(let k=0;k<4;k++)r[c*4+y]+=a[k*4+y]*b[c*4+k];return r};
const norm=a=>{const n=Math.hypot(...a);return a.map(x=>x/n)};
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
function look(eye,target){const z=norm(eye.map((x,i)=>x-target[i])),x=norm(cross([0,1,0],z)),y=cross(z,x),dot=a=>-a.reduce((s,v,i)=>s+v*eye[i],0);return new Float32Array([x[0],y[0],z[0],0,x[1],y[1],z[1],0,x[2],y[2],z[2],0,dot(x),dot(y),dot(z),1])}
function perspective(aspect){const f=1/Math.tan(.64/2),near=.01,far=10;return new Float32Array([f/aspect,0,0,0,0,f,0,0,0,0,(far+near)/(near-far),-1,0,0,2*far*near/(near-far),0])}
let terrainDataPromise;
export async function mountTerrain(canvas,labels,cells,selected,onSelect,options={}){
 const gl=canvas.getContext('webgl',{antialias:true,alpha:false,preserveDrawingBuffer:true});
 if(!gl)throw Error('当前浏览器未启用三维绘制');
 terrainDataPromise??=fetch('/assets/terrain.json').then(r=>r.json());const data=await terrainDataPromise;
 if(!canvas.isConnected)return {destroy(){}};
 const vertex=`attribute vec3 aPosition;attribute vec3 aNormal;attribute vec2 aUv;uniform mat4 uMvp;uniform float uExaggeration;varying vec2 vUv;varying float vLight;varying float vHeight;void main(){vec3 p=aPosition;p.y*=uExaggeration;gl_Position=uMvp*vec4(p,1.);vUv=aUv;vec3 n=normalize(vec3(aNormal.x,aNormal.y/uExaggeration,aNormal.z));vLight=.63+.37*max(dot(n,normalize(vec3(-.5,1.,.4))),0.);vHeight=aPosition.y;}`;
 const fragment=`precision mediump float;varying vec2 vUv;varying float vLight;varying float vHeight;uniform sampler2D uTexture;uniform sampler2D uRegions;uniform float uStyle;uniform float uSpan;void main(){vec3 color=texture2D(uTexture,vUv).rgb;float l=dot(color,vec3(.21,.72,.07));if(uStyle>.5){float contour=step(.94,fract(vHeight*uSpan/20.));vec2 grid=abs(fract(vUv*vec2(80.,40.))-.5);float wire=step(.485,max(grid.x,grid.y));color=mix(vec3(.035,.13,.22),vec3(.08,.36,.48),clamp(l*1.4,0.,1.))*vLight;color+=vec3(.02,.15,.19)*contour+vec3(.0,.055,.09)*wire;}else{color=mix(vec3(l),color,.72);color=pow(color,vec3(.88))*vLight;}vec4 layer=texture2D(uRegions,vUv);gl_FragColor=vec4(mix(color,layer.rgb,layer.a),1.);}`;
 function shader(type,code){const s=gl.createShader(type);gl.shaderSource(s,code);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));return s}
 const program=gl.createProgram(),vs=shader(gl.VERTEX_SHADER,vertex),fs=shader(gl.FRAGMENT_SHADER,fragment);gl.attachShader(program,vs);gl.attachShader(program,fs);gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));gl.useProgram(program);
 const {width:W,height:H,elevations_m:E,bounds_utm:B}=data,span=B[2]-B[0],ratio=(B[3]-B[1])/span,vertices=[],indices=[];
 const elevation=(x,y)=>E[Math.max(0,Math.min(H-1,y))*W+Math.max(0,Math.min(W-1,x))]/span;
 for(let y=0;y<H;y++)for(let x=0;x<W;x++){
  const nx=-(elevation(x+1,y)-elevation(x-1,y))/(2/(W-1)),nz=-(elevation(x,y+1)-elevation(x,y-1))/(2*ratio/(H-1)),n=norm([nx,1,nz]);
  vertices.push(x/(W-1)-.5,elevation(x,y), (y/(H-1)-.5)*ratio,...n,x/(W-1),y/(H-1));
 }
 for(let y=0;y<H-1;y++)for(let x=0;x<W-1;x++){const i=y*W+x;indices.push(i,i+W,i+1,i+1,i+W,i+W+1)}
 const vb=gl.createBuffer(),ib=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,vb);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(vertices),gl.STATIC_DRAW);gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,ib);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,new Uint16Array(indices),gl.STATIC_DRAW);
 [['aPosition',3,0],['aNormal',3,12],['aUv',2,24]].forEach(([name,size,offset])=>{const id=gl.getAttribLocation(program,name);gl.enableVertexAttribArray(id);gl.vertexAttribPointer(id,size,gl.FLOAT,false,32,offset)});
 const texture=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,texture);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,1,1,0,gl.RGBA,gl.UNSIGNED_BYTE,new Uint8Array([95,100,98,255]));
 // Keep the boundary texture separate so timeline playback only uploads the satellite image.
 const overlay=document.createElement('canvas');
 overlay.width=2010;overlay.height=1026;
 const layer=gl.createTexture(), pen=overlay.getContext('2d');
 gl.activeTexture(gl.TEXTURE1);
 gl.bindTexture(gl.TEXTURE_2D,layer);
 gl.uniform1i(gl.getUniformLocation(program,'uRegions'),1);
 for(const param of [gl.TEXTURE_WRAP_S,gl.TEXTURE_WRAP_T])gl.texParameteri(gl.TEXTURE_2D,param,gl.CLAMP_TO_EDGE);
 for(const param of [gl.TEXTURE_MIN_FILTER,gl.TEXTURE_MAG_FILTER])gl.texParameteri(gl.TEXTURE_2D,param,gl.LINEAR);
 function zones(id){
   pen.clearRect(0,0,overlay.width,overlay.height);
   const pt=xy=>mineImagePoint(xy,overlay.width,overlay.height);
   drawZones(pen,pt,id,2.7);
   drawGrids(pen,pt,2.8,false);
   gl.activeTexture(gl.TEXTURE1);
   gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,overlay);
   gl.activeTexture(gl.TEXTURE0);
   draw();
 }
 gl.activeTexture(gl.TEXTURE0);
 let visualStyle=options.style==='satellite'?0:1;
 const initial={azimuth:options.camera?.azimuth??.32,pitch:options.camera?.pitch??.82,distance:options.camera?.distance??1.35};
 let azimuth=initial.azimuth,pitch=initial.pitch,distance=initial.distance,exaggeration=2.5,dead=false,drag=null,lastMatrix;
 const pins=cells.map(c=>{const ring=c.utm.slice(0,4),cx=ring.reduce((s,p)=>s+p[0],0)/4,cy=ring.reduce((s,p)=>s+p[1],0)/4,u=(cx-B[0])/span,v=(B[3]-cy)/(B[3]-B[1]),ix=Math.round(u*(W-1)),iy=Math.round(v*(H-1)),button=document.createElement('button');button.className='map-pin'+(c.id===selected?' active':'')+(c.published?'':' dim');button.textContent=c.id;button.setAttribute('aria-label','查看网格 '+c.id);button.dataset.cell=c.id;labels.append(button);return {button,pos:[u-.5,elevation(ix,iy),(v-.5)*ratio]}});
 const mvpLocation=gl.getUniformLocation(program,'uMvp'),exLocation=gl.getUniformLocation(program,'uExaggeration');
 function draw(){if(dead||!canvas.isConnected)return;const width=canvas.clientWidth,height=canvas.clientHeight,dpr=Math.min(window.devicePixelRatio||1,2);canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);gl.viewport(0,0,canvas.width,canvas.height);gl.clearColor(.027,.063,.098,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);gl.enable(gl.DEPTH_TEST);const viewDistance=distance*Math.min(1,Math.max(.85,1.8/(width/height)))*Math.max(1,1.5/(width/height));const eye=[viewDistance*Math.sin(azimuth)*Math.cos(pitch),viewDistance*Math.sin(pitch),viewDistance*Math.cos(azimuth)*Math.cos(pitch)];lastMatrix=multiply(perspective(width/height),look(eye,[0,-.015,0]));gl.uniformMatrix4fv(mvpLocation,false,lastMatrix);gl.uniform1f(exLocation,exaggeration);gl.uniform1f(gl.getUniformLocation(program,'uStyle'),visualStyle);gl.uniform1f(gl.getUniformLocation(program,'uSpan'),span);canvas.dataset.style=visualStyle?'technical':'satellite';gl.drawElements(gl.TRIANGLES,indices.length,gl.UNSIGNED_SHORT,0);for(const pin of pins){const p=[pin.pos[0],pin.pos[1]*exaggeration+.004,pin.pos[2],1],clip=[0,0,0,0];for(let r=0;r<4;r++)for(let c=0;c<4;c++)clip[r]+=lastMatrix[c*4+r]*p[c];pin.button.style.left=((clip[0]/clip[3]+1)*width/2)+'px';pin.button.style.top=((1-clip[1]/clip[3])*height/2)+'px';pin.button.hidden=!regions.grids||clip[3]<=0}canvas.dataset.rendered='true';canvas.dataset.triangles=String(indices.length/3)}
 let pending;
 function applyTexture(image){
   if(dead)return;
   gl.bindTexture(gl.TEXTURE_2D,texture);
   gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,image);
   canvas.dataset.texture='ready';
   draw();
 }
 function photo(url,decoded){
   if(pending)pending.onload=null;
   pending=null;
   if(decoded)return applyTexture(decoded);
   canvas.dataset.texture='loading';
   const image=pending=new Image();
   image.onload=()=>applyTexture(image);
   image.src=url;
 }
 zones(regions.current);
 photo(options.texture || data.texture);
 const onDown=e=>{drag=[e.clientX,e.clientY];canvas.setPointerCapture(e.pointerId)},onMove=e=>{if(!drag)return;azimuth-=(e.clientX-drag[0])*.006;pitch=Math.max(.22,Math.min(1.48,pitch+(e.clientY-drag[1])*.006));drag=[e.clientX,e.clientY];draw()},onUp=()=>drag=null,onWheel=e=>{e.preventDefault();distance=Math.max(.7,Math.min(3,distance*Math.exp(e.deltaY*.001)));draw()},onKey=e=>{if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','+','-'].includes(e.key))return;e.preventDefault();if(e.key==='ArrowLeft')azimuth-=.15;if(e.key==='ArrowRight')azimuth+=.15;if(e.key==='ArrowUp')pitch=Math.min(1.48,pitch+.1);if(e.key==='ArrowDown')pitch=Math.max(.22,pitch-.1);if(e.key==='+')distance=Math.max(.7,distance-.1);if(e.key==='-')distance=Math.min(3,distance+.1);draw()};
 canvas.addEventListener('pointerdown',onDown);canvas.addEventListener('pointermove',onMove);canvas.addEventListener('pointerup',onUp);canvas.addEventListener('pointercancel',onUp);canvas.addEventListener('wheel',onWheel,{passive:false});canvas.addEventListener('keydown',onKey);const observer=new ResizeObserver(draw);observer.observe(canvas);draw();
 return {data,photo,zones,style(value){visualStyle=value==='satellite'?0:1;draw()},reset(){azimuth=initial.azimuth;pitch=initial.pitch;distance=initial.distance;draw()},top(){azimuth=0;pitch=1.47;draw()},zoom(delta){distance=Math.max(.7,Math.min(3,distance+delta));draw()},exaggerate(value){exaggeration=value;draw()},destroy(){dead=true;observer.disconnect();if(pending)pending.onload=null;gl.deleteBuffer(vb);gl.deleteBuffer(ib);gl.deleteTexture(layer);gl.deleteTexture(texture);gl.deleteProgram(program);gl.deleteShader(vs);gl.deleteShader(fs);gl.getExtension('WEBGL_lose_context')?.loseContext()}};
}

