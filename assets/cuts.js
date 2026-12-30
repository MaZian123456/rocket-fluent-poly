$('title').textContent=document.title=cfg.title;
$('counts').textContent=cfg.faces.toLocaleString()+' 个多边形面 · '+keys.length+' 个分区 · '+cfg.cuts.length+' 个切面 · '+cfg.unit;
$('source').textContent=$('source').title=cfg.sha256?'SHA-256  '+cfg.sha256:'';
$('sectionMode').hidden=!cfg.cuts.length;
const cuts=(()=>{
  const area=$('section'),canvas=$('slice'),ctx=canvas.getContext('2d'),busy=$('cutBusy');
  let seq=0,current=-1,data=null,cx=0,cy=0,k=1,base=1,W=0,H=0,ratio=1,drag=null,pending=false;
  const fmt=x=>Number(x.toPrecision(9));
  function paint(){
    if(pending||!data||pane3)return;
    pending=true;requestAnimationFrame(()=>{
      pending=false;if(!data||pane3)return;
      ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,W,H);
      const p=cfg.cuts[current],v=data;
      function layer(first,last,color,line){
        ctx.strokeStyle=color;ctx.lineWidth=line;ctx.beginPath();let count=0;
        for(let i=first*4;i<last*4;i+=4){
          const x=(v[i]-cx)*k+W/2,y=H/2-(v[i+1]-cy)*k,a=(v[i+2]-cx)*k+W/2,b=H/2-(v[i+3]-cy)*k;
          if((x<0&&a<0)||(y<0&&b<0)||(x>W&&a>W)||(y>H&&b>H))continue;
          ctx.moveTo(x,y);ctx.lineTo(a,b);
          if(++count===4096){ctx.stroke();ctx.beginPath();count=0;}
        }
        ctx.stroke();
      }
      if($('inside').checked)layer(0,p.inside,'#44657b',.83);
      if($('boundary').checked)layer(p.inside,p.count,'#c35826',1.65);
      const d=Math.min(W*.16,120)/k,f=10**Math.floor(Math.log10(d)),v0=([5,2,1].find(x=>x*f<=d)||1)*f;
      $('scale2').style.width=(v0*k)+'px';$('scale2').textContent=fmt(v0)+' '+cfg.unit;
      area.dataset.frame=String(seq);
    });
  }
  function resize(){
    if(pane3||!area.clientWidth)return;
    const oldW=W,oldH=H;
    W=area.clientWidth;H=area.clientHeight;
    if(oldW&&oldH){let f=Math.min(W/oldW,H/oldH);k*=f;base*=f;}
    ratio=Math.min(window.devicePixelRatio||1,2);
    canvas.width=Math.round(W*ratio);canvas.height=Math.round(H*ratio);paint();
  }
  function fit(local=false){
    if(!data)return;
    const cut=cfg.cuts[current];
    const [x,y,a,b]=local===true&&cut.focus?cut.focus:cut.box;
    cx=(x+a)/2;cy=(y+b)/2;
    k=base=.87*Math.min(W/Math.max(1e-20,a-x),H/Math.max(1e-20,b-y));
    paint();
  }
  async function change(i){
    const ticket=++seq;
    current=i;data=null;ctx.clearRect(0,0,canvas.width,canvas.height);
    const p=cfg.cuts[i];
    $('focus2').hidden=!p.focus;
    $('cutTitle').textContent=p.label+' · '+p.count.toLocaleString()+' 条截线';
    $('plane').textContent='单位法向 ('+p.normal.map(fmt).join(', ')+') · 偏置 '+fmt(p.offset)+' '+cfg.unit;
    $('point2').textContent='';
    [...$('cuts').children].forEach((b,j)=>b.setAttribute('aria-pressed',String(j===i)));
    busy.hidden=false;busy.textContent='正在读取切面';
    try{
      const b=atob($('sectionData'+i).textContent.trim()),bytes=new Uint8Array(b.length);
      for(let j=0;j<bytes.length;j++)bytes[j]=b.charCodeAt(j);
      const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
      const raw=await new Response(stream).arrayBuffer();
      if(ticket!==seq)return;
      if(raw.byteLength!==32*p.count)throw Error('切面数据长度不符');
      data=new Float64Array(raw);busy.hidden=true;fit();
    }catch(e){if(ticket===seq)busy.textContent='读取切面失败 · '+e.message;}
  }
  function zoom(f,x=0,y=0){
    if(!data)return;
    const next=clamp(k*f,base/16,base*1e7);
    cx+=x/k-x/next;cy-=y/k-y/next;k=next;paint();
  }
  function pointer(e){
    const b=canvas.getBoundingClientRect();
    return [e.clientX-b.left-W/2,e.clientY-b.top-H/2];
  }
  canvas.oncontextmenu=e=>e.preventDefault();
  canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag=pointer(e);};
  canvas.onpointermove=e=>{
    if(!data)return;
    const [x,y]=pointer(e);
    if(drag){cx-=(x-drag[0])/k;cy+=(y-drag[1])/k;drag=[x,y];paint();}
    const p=cfg.cuts[current];
    const xyz=p.normal.map((n,j)=>n*p.offset+p.u[j]*(cx+x/k)+p.v[j]*(cy-y/k));
    $('point2').textContent='光标  XYZ  ('+xyz.map(fmt).join(', ')+') '+cfg.unit;
  };
  canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=()=>{drag=null;};
  canvas.addEventListener('wheel',e=>{e.preventDefault();zoom(Math.exp(-Math.sign(e.deltaY)*.25),...pointer(e));},{passive:false});
  canvas.ondblclick=fit;
  $('focus2').onclick=()=>fit(true);
  $('reset2').onclick=fit;$('plus2').onclick=()=>zoom(1.6);$('minus2').onclick=()=>zoom(1/1.6);
  $('inside').onchange=$('boundary').onchange=paint;
  cfg.cuts.forEach((p,i)=>{
    const b=document.createElement('button');b.textContent=p.label;b.onclick=()=>change(i);$('cuts').append(b);
  });
  new ResizeObserver(resize).observe(area);
  return {open(){resize();if(current<0&&cfg.cuts.length)change(0);else paint();}};
})();
