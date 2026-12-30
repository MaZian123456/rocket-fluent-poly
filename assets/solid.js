"use strict";
const $=id=>document.getElementById(id);
const cfg=JSON.parse($('solidMeta').textContent),stage=$('solidArea'),busy=$('solidBusy');
const views=cfg.views;
const groups=cfg.groups,keys=Object.keys(groups),boxes=new Map(),tiles=[],pages=[];
const cross=(v,w)=>[v[1]*w[2]-v[2]*w[1],v[2]*w[0]-v[0]*w[2],v[0]*w[1]-v[1]*w[0]];
const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2],unit=v=>v.map(x=>x/Math.hypot(...v));
const sub=(a,b)=>a.map((x,i)=>x-b[i]),clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const mix=(a,b,t)=>a.map((x,i)=>x*Math.cos(t)+b[i]*Math.sin(t));
const span=(dir,e)=>Math.abs(dir[0])*e[0]+Math.abs(dir[1])*e[1]+Math.abs(dir[2])*e[2];
const rgb=h=>[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255);
for(const g of Object.values(groups))g.rgb=rgb(g.color);
let pane3=true,ready=false,active=0,camera={},w=0,h=0,px=1,raf=0,drag=null,pivot=false;
let gpu=null,program,fence,uniform={},worker,workerBusy=false,queued=null,canvas=$('solid'),needsFrame=false;
let revision=0;
function mode(is3){
  pane3=is3;$('solidPanel').hidden=!is3;$('cutPanel').hidden=is3;
  for(const [id,on] of [['surfaceMode',is3],['sectionMode',!is3]]){
    $(id).classList.toggle('on',on);$(id).setAttribute('aria-pressed',String(on));
  }
  if(is3){resize();request();}else cuts.open();
}
$('surfaceMode').onclick=()=>mode(true);
$('sectionMode').onclick=()=>mode(false);
function select(i){
  active=i;
  const {target,dir,size,show,half}=views[i],n=unit(dir);
  const r=unit(cross(Math.abs(n[2])>.995?[0,1,0]:[0,0,1],n));
  const u=unit(cross(n,r));
  const k=half ? .86*Math.min(w/(2*span(r,half)),h/(2*span(u,half))) : .86*Math.min(w,h)/size;
  camera={o:[...target],n,r,u,sx:0,sy:0,k};
  for(const [g,b] of boxes)b.checked=show.includes(g);
  [...$('presets3').children].forEach((b,k)=>{b.classList.toggle('on',i===k);b.setAttribute('aria-pressed',String(i===k));});
  pivot=false;$('center3').textContent='';request();
}
function zoom(f,x=0,y=0){
  const c=camera,k=clamp(c.k*f,Math.min(w,h)/cfg.span/20,1e8*Math.max(w,h)/cfg.span);
  c.sx=x+(c.sx-x)*k/c.k;c.sy=y+(c.sy-y)*k/c.k;c.k=k;request();
}
function rotate(a,b){
  const c=camera;
  c.n=unit(mix(c.n,c.r,-a));
  c.r=unit(cross(c.u,c.n));
  c.n=unit(mix(c.n,c.u,b));
  c.u=unit(cross(c.n,c.r));
}
function request(){
  needsFrame=true;
  if(pane3&&ready&&!raf)raf=requestAnimationFrame(draw);
}
function resize(){
  if(!pane3||!stage.clientWidth)return;
  const ow=w,oh=h;w=stage.clientWidth;h=stage.clientHeight;
  if(ow>0&&oh>0){const f=Math.min(w/ow,h/oh);camera.k*=f;camera.sx*=f;camera.sy*=f;}
  px=Math.min(gpu?2:1.3,window.devicePixelRatio||1,Math.sqrt(3400000/(w*h)));
  canvas.width=Math.round(w*px);canvas.height=Math.round(h*px);request();
}
function projection(tile){
  const c=camera,d=sub(tile.o,c.o),m=tile.half;
  return {x:dot(c.r,d),y:dot(c.u,d),z:dot(c.n,d),ex:span(c.r,m),ey:span(c.u,m),ez:span(c.n,m)};
}
function visible(t){return boxes.get(t.group).checked}
function updateLabels(){
  const c=camera,point=$('pivot3');
  point.hidden=!pivot;point.style.left=(w/2+c.sx)+'px';point.style.top=(h/2+c.sy)+'px';
  const n=keys.reduce((t,k)=>t+(boxes.get(k).checked?groups[k].faces:0),0);
  $('solidTitle').textContent=(n?n.toLocaleString('en-US')+' 个原始面':'请勾选表面分组')+' · '+(gpu?'WebGL 2':'软件绘制');
  const amount=Math.min(w*.16,118)/c.k,d=10**Math.floor(Math.log10(amount));
  const value=([5,2,1].find(t=>t*d<=amount)||1)*d;
  $('scale3').style.width=(value*c.k)+'px';$('scale3').textContent=Number(value.toPrecision(3))+' '+cfg.unit;
  $('triad').innerHTML=[0,1,2].sort((a,b)=>c.n[a]-c.n[b]).map(i=>{
    const x=c.r[i],y=-c.u[i],col=['#b43c32','#137c66','#175eae'][i];
    return '<path d="M48 48 L'+(48+30*x)+' '+(48+30*y)+'" stroke="'+col+'" stroke-width="2"/><text x="'+(48+39*x)+'" y="'+(52+39*y)+'" font-size="12" font-weight="bold" text-anchor="middle" fill="'+col+'">'+'XYZ'[i]+'</text>';
  }).join('');
}
function draw(){
  raf=0;if(!pane3||!ready)return;
  if(gpu&&fence){
    const code=gpu.clientWaitSync(fence,0,0);
    if(code===gpu.TIMEOUT_EXPIRED){request();return;}
    gpu.deleteSync(fence);fence=null;
  }
  needsFrame=false;
  const c=camera,shown=[];
  let depth=1e-15;
  for(const t of tiles){
    if(!visible(t))continue;
    const p=projection(t);
    if(Math.abs(c.sx+p.x*c.k)>w/2+p.ex*c.k+2||Math.abs(c.sy-p.y*c.k)>h/2+p.ey*c.k+2)continue;
    depth=Math.max(depth,(Math.abs(p.z)+p.ez)*1.02);
    shown.push(t);
  }
  updateLabels();
  const wire=$('wire3').checked;
  if(gpu){
    const g=gpu,u=uniform;
    g.viewport(0,0,canvas.width,canvas.height);g.clear(g.COLOR_BUFFER_BIT|g.DEPTH_BUFFER_BIT);
    g.uniform3fv(u.R,c.r);g.uniform3fv(u.U,c.u);g.uniform3fv(u.N,c.n);
    g.uniform3f(u.scale,2*c.k/w,2*c.k/h,1/depth);
    g.uniform2f(u.pan,2*c.sx/w,-2*c.sy/h);
    g.uniform1f(u.pixel,px);g.uniform1f(u.wire,wire?1:0);
    let last=-1;
    for(const t of shown){
      if(t.page!==last){
        const page=pages[t.page];last=t.page;
        g.bindTexture(g.TEXTURE_2D,page.texture);g.bindVertexArray(page.vao);
      }
      g.uniform3fv(u.offset,sub(t.o,c.o));g.uniform3fv(u.tint,t.color);
      g.drawArrays(g.TRIANGLES,t.start,3*t.nt);
    }
    fence=g.fenceSync(g.SYNC_GPU_COMMANDS_COMPLETE,0);g.flush();
    stage.dataset.frame=String(++revision);
  }else{
    const msg={camera:structuredClone(c),shown:shown.map(t=>t.id),w:canvas.width,h:canvas.height,px,wire};
    if(workerBusy){queued=msg;return;}
    workerBusy=true;worker.postMessage(msg);
  }
}
function pick(sx,sy){
  const c=camera,xx=(sx-c.sx)/c.k,yy=(c.sy-sy)/c.k;
  let best=-Infinity,zone=null;
  const projected=new Float64Array(65536*3);
  for(const t of tiles){
    if(!visible(t))continue;
    const p=projection(t);
    if(Math.abs(p.x-xx)>p.ex*1.000001+Number.EPSILON||Math.abs(p.y-yy)>p.ey*1.000001+Number.EPSILON||p.z+p.ez<best)continue;
    const v=t.xyz,id=t.idx,R=c.r,U=c.u,N=c.n;
    for(let i=0;i<v.length;i+=3){
      const x=v[i],y=v[i+1],z=v[i+2];
      projected[i]=p.x-xx+R[0]*x+R[1]*y+R[2]*z;
      projected[i+1]=p.y-yy+U[0]*x+U[1]*y+U[2]*z;
      projected[i+2]=p.z+N[0]*x+N[1]*y+N[2]*z;
    }
    for(let j=0;j<id.length;j+=3){
      const a=id[j]*3,b=id[j+1]*3,d=id[j+2]*3;
      const ax=projected[a],ay=projected[a+1],bx=projected[b],by=projected[b+1],dx=projected[d],dy=projected[d+1];
      const f=bx*dy-by*dx,l=dx*ay-dy*ax,m=ax*by-ay*bx,det=f+l+m;
      if(!det||f/det< -1e-8||l/det< -1e-8||m/det< -1e-8)continue;
      const z=(f*projected[a+2]+l*projected[b+2]+m*projected[d+2])/det;
      if(z>=best){best=z;zone=t.zone;}
    }
  }
  if(zone===null){$('center3').textContent='未命中表面，请双击可见网格。';return;}
  // Orthographic orbit. Compensate for the changed origin so the selected point stays under the cursor.
  c.o=c.o.map((u,i)=>u+xx*c.r[i]+yy*c.u[i]+best*c.n[i]);c.sx=sx;c.sy=sy;
  $('center3').textContent='旋转中心 · '+zone+' · ('+c.o.map(x=>Number(x.toPrecision(9))).join(', ')+') '+cfg.unit;
  pivot=true;request();
}
function failure(e){
  busy.hidden=false;busy.textContent='三维显示失败。'+(e.message||String(e))+'　仍可切换到体网格剖面。';
  console.error(e);
}
function software(){
  if(worker)return;
  gpu=null;fence=null;
  $('solid').hidden=true;canvas=$('cpu');canvas.hidden=false;resize();
  const ctx=canvas.getContext('2d'),url=URL.createObjectURL(new Blob([$('rasterScript').textContent],{type:'text/javascript'}));
  worker=new Worker(url);URL.revokeObjectURL(url);
  worker.onerror=failure;
  worker.onmessage=ev=>{
    const p=ev.data;
    if(p.w===canvas.width&&p.h===canvas.height){
      ctx.putImageData(new ImageData(new Uint8ClampedArray(p.rgba),p.w,p.h),0,0);
      stage.dataset.frame=String(++revision);
    }
    workerBusy=false;
    if(queued){workerBusy=true;worker.postMessage(queued);queued=null;}
  };
  if(tiles.length)worker.postMessage({tiles});request();
}
function webgl(){
  const gl=canvas.getContext('webgl2',{alpha:true,antialias:true,depth:true,powerPreference:'high-performance',preserveDrawingBuffer:true});
  if(!gl)throw Error('WebGL2 unavailable');
  const vert='#version 300 es\n'+
  'precision highp float; precision highp int; layout(location=0) in uint packedVertex; uniform highp sampler2D xyz;'+
  'uniform vec3 offset,scale,R,U,N; uniform vec2 pan; flat out uint mask; out vec3 bary,P;'+
  'void main(){int i=int(packedVertex>>3u); mask=packedVertex&7u; vec3 pt=texelFetch(xyz,ivec2(i%1024,i/1024),0).xyz+offset;'+
  'P=vec3(dot(pt,R),dot(pt,U),dot(pt,N));gl_Position=vec4(P.xy*scale.xy+pan,-P.z*scale.z,1.);'+
  'int b=gl_VertexID%3;bary=vec3(b==0?1.:0.,b==1?1.:0.,b==2?1.:0.);}';
  const frag='#version 300 es\n'+
  'precision highp float;precision highp int; flat in uint mask;in vec3 bary,P;uniform vec3 tint;uniform float pixel,wire;out vec4 color;'+
  'void main(){vec3 dx=dFdx(P),dy=dFdy(P);vec3 n=normalize(cross(dx,dy));if(n.z<0.)n=-n;'+
  'float lum=.51+.36*max(0.,dot(n,normalize(vec3(-.35,.61,.77))))+.16*abs(n.z);'+
  'vec3 lit=tint*lum+.062*pow(max(0.,dot(n,normalize(vec3(-.25,.3,1.)))),17.);'+
  'vec3 bx=dFdx(bary),by=dFdy(bary);vec3 grad=sqrt(bx*bx+by*by)+1.e-12;vec3 dist=bary/grad;'+
  'vec3 show=vec3((mask&1u)!=0u?1.:0.,(mask&2u)!=0u?1.:0.,(mask&4u)!=0u?1.:0.);'+
  'vec3 edge=(1.-smoothstep(vec3(max(0.,pixel*.43-.49)),vec3(pixel*.43+.49),dist))*show*wire;'+
  'vec3 el=grad/max(1.e-14,abs(bx.x*by.y-bx.y*by.x));edge*=smoothstep(vec3(1.65),vec3(5.),el/pixel);'+
  'float line=max(edge.x,max(edge.y,edge.z));color=vec4(mix(lit,vec3(.035,.096,.145),line*.94),1.);}';
  program=gl.createProgram();
  for(const [type,src] of [[gl.VERTEX_SHADER,vert],[gl.FRAGMENT_SHADER,frag]]){
    const sh=gl.createShader(type);gl.shaderSource(sh,src);gl.compileShader(sh);
    if(!gl.getShaderParameter(sh,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(sh));
    gl.attachShader(program,sh);
  }
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  for(const name of ['offset','scale','pan','R','U','N','tint','wire','pixel'])uniform[name]=gl.getUniformLocation(program,name);
  gl.enable(gl.DEPTH_TEST);gl.depthFunc(gl.LEQUAL);gl.clearColor(0,0,0,0);
  canvas.addEventListener('webglcontextlost',e=>{e.preventDefault();software()});
  gpu=gl;
}
function upload(records){
  if(!gpu){worker.postMessage({tiles:records});return;}
  const g=gpu,sz=records.reduce((n,t)=>n+t.nv,0);
  const height=Math.ceil(sz/1024),data=new Float32Array(1024*height*4);
  const ids=new Uint32Array(records.reduce((n,t)=>n+3*t.nt,0));
  let s=0,j=0;
  for(const t of records){
    t.start=j;
    for(let i=0;i<t.nv;i++){
      const d=(i+s)*4;data[d]=t.xyz[i*3];data[d+1]=t.xyz[i*3+1];data[d+2]=t.xyz[i*3+2];
    }
    for(let i=0;i<t.idx.length;i++)ids[j++]=((s+t.idx[i])<<3)|t.masks[Math.floor(i/3)];
    s+=t.nv;
  }
  const texture=g.createTexture();g.bindTexture(g.TEXTURE_2D,texture);
  g.texParameteri(g.TEXTURE_2D,g.TEXTURE_MIN_FILTER,g.NEAREST);g.texParameteri(g.TEXTURE_2D,g.TEXTURE_MAG_FILTER,g.NEAREST);
  g.texImage2D(g.TEXTURE_2D,0,g.RGBA32F,1024,height,0,g.RGBA,g.FLOAT,data);
  const vao=g.createVertexArray();g.bindVertexArray(vao);
  const buffer=g.createBuffer();g.bindBuffer(g.ARRAY_BUFFER,buffer);g.bufferData(g.ARRAY_BUFFER,ids,g.STATIC_DRAW);
  g.enableVertexAttribArray(0);g.vertexAttribIPointer(0,1,g.UNSIGNED_INT,0,0);
  if(g.getError()!==g.NO_ERROR){software();return;}
  pages.push({texture,vao,buffer});
}
async function unpack(){
  for(let i=0;i<cfg.pages.length;i++){
    busy.textContent='读取表面网格 '+(i+1)+' / '+cfg.pages.length;
    const page=cfg.pages[i],el=$('tilePage'+i);
    const txt=atob(el.textContent.trim()),zip=new Uint8Array(txt.length);
    for(let j=0;j<txt.length;j++)zip[j]=txt.charCodeAt(j);
    el.remove();
    const stream=new Blob([zip]).stream().pipeThrough(new DecompressionStream('deflate'));
    const data=await new Response(stream).arrayBuffer();
    let seek=0;
    for(const t of page.tiles){
      t.page=i;t.id=tiles.length;t.color=groups[t.group].rgb;
      t.xyz=new Float32Array(data,seek,t.nv*3);seek+=12*t.nv;
      t.idx=new Uint16Array(data,seek,t.nt*3);seek+=6*t.nt;
      t.masks=new Uint8Array(data,seek,t.nt);seek=(seek+t.nt+3)&~3;
      tiles.push(t);
    }
    if(seek!==page.bytes||seek!==data.byteLength)throw Error('分片长度不匹配');
    upload(page.tiles);
  }
  ready=true;busy.hidden=true;request();
}
for(const [i,v] of views.entries()){
  const b=document.createElement('button');b.textContent=v.label;b.onclick=()=>select(i);$('presets3').append(b);
}
for(const id of keys){
  const g=groups[id],label=document.createElement('label'),b=document.createElement('input'),sw=document.createElement('i');
  b.type='checkbox';b.id='zone-'+id;
  sw.style.setProperty('--c',g.color);label.append(b,sw,g.name);$('groups3').append(label);
  boxes.set(id,b);
  b.onchange=()=>{
    pivot=false;$('center3').textContent='';
    request();
  };
}
$('wire3').onchange=request;
$('plus3').onclick=()=>zoom(1.65);$('minus3').onclick=()=>zoom(1/1.65);$('reset3').onclick=()=>select(active);
function pointer(e){const b=stage.getBoundingClientRect();return [e.clientX-b.left-b.width/2,e.clientY-b.top-b.height/2];}
stage.addEventListener('wheel',e=>{e.preventDefault();zoom(Math.exp(-Math.sign(e.deltaY)*.24),...pointer(e));},{passive:false});
stage.oncontextmenu=e=>e.preventDefault();
stage.onpointerdown=e=>{
  if(!ready)return;stage.setPointerCapture(e.pointerId);
  drag={x:e.clientX,y:e.clientY,pan:e.button!==0||e.shiftKey};
};
stage.onpointermove=e=>{
  if(!drag)return;
  const x=e.clientX-drag.x,y=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY;
  if(drag.pan){camera.sx+=x;camera.sy+=y;}else rotate(x*.007,-y*.007);
  request();
};
stage.onpointerup=stage.onpointercancel=stage.onlostpointercapture=()=>{drag=null;};
stage.ondblclick=e=>{if(pane3&&ready&&e.button===0)pick(...pointer(e));};
try{webgl()}catch(e){console.warn(e.message);software();}
resize();select(0);
new ResizeObserver(resize).observe(stage);
unpack().catch(failure);
