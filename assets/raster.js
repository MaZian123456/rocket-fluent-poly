"use strict";
// CPU fallback for a browser without WebGL2. Same triangles, edge flags and z test.
const tiles=[],screen=new Float64Array(65536*3);
let depth;
const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
self.onmessage=({data})=>{
  if(data.tiles){for(const t of data.tiles)tiles[t.id]=t;return;}
  const {shown,w,h,wire,camera:c,px}=data;
  const rgba=new Uint8ClampedArray(w*h*4);
  if(!depth||depth.length!==w*h)depth=new Float32Array(w*h);
  depth.fill(-Infinity);
  const scale=c.k*px,R=c.r,U=c.u,N=c.n;
  for(const k of shown){
    const t=tiles[k],v=t.xyz,idx=t.idx,col=t.color,d=t.o.map((x,i)=>x-c.o[i]);
    const tx=w/2+c.sx*px+scale*dot(d,R),ty=h/2+c.sy*px-scale*dot(d,U),tz=dot(d,N);
    for(let i=0;i<v.length;i+=3){
      const x=v[i],y=v[i+1],z=v[i+2];
      screen[i]=tx+scale*(R[0]*x+R[1]*y+R[2]*z);
      screen[i+1]=ty-scale*(U[0]*x+U[1]*y+U[2]*z);
      screen[i+2]=tz+N[0]*x+N[1]*y+N[2]*z;
    }
    for(let i=0;i<idx.length;i+=3){
      const a=3*idx[i],b=3*idx[i+1],q=3*idx[i+2];
      const ax=screen[a],ay=screen[a+1],bx=screen[b],by=screen[b+1],cx=screen[q],cy=screen[q+1];
      const l=Math.max(0,Math.ceil(Math.min(ax,bx,cx)-.5)),r=Math.min(w-1,Math.floor(Math.max(ax,bx,cx)-.5));
      const bottom=Math.min(h-1,Math.floor(Math.max(ay,by,cy)-.5)),top=Math.max(0,Math.ceil(Math.min(ay,by,cy)-.5));
      if(l>r||top>bottom)continue;
      const sx=bx-ax,sy=by-ay,ux=cx-ax,uy=cy-ay,det=sx*uy-sy*ux;
      if(Math.abs(det)<1e-14)continue;
      const az=screen[a+2],sz=screen[b+2]-az,uz=screen[q+2]-az;
      const nx=-scale*(sz*uy-sy*uz)/det,ny=scale*(sx*uz-ux*sz)/det,il=1/Math.sqrt(nx*nx+ny*ny+1);
      const lum=.51+.36*Math.max(0.,(-.35*nx+.61*ny+.77)*il)+.16*il;
      const m=wire?t.masks[i/3]:0,da=Math.abs(det);
      const m0=(m&1)?Math.sqrt((bx-cx)**2+(by-cy)**2):0,m1=(m&2)?Math.sqrt(ux*ux+uy*uy):0,m2=(m&4)?Math.sqrt(sx*sx+sy*sy):0;
      for(let y=top;y<=bottom;y++)for(let x=l;x<=r;x++){
        const tx=x+.5-ax,ty=y+.5-ay,u=(tx*uy-ty*ux)/det,v=(ty*sx-tx*sy)/det;
        if(u<0||v<0||u+v>1)continue;
        const z=az+sz*u+uz*v,j=y*w+x;
        if(z<depth[j])continue;
        depth[j]=z;
        let f=0;
        if(m0>2*px)f=Math.max(f,Math.min(1,m0/(6*px))*(.5+.45*px-(1-u-v)*da/m0));
        if(m1>2*px)f=Math.max(f,Math.min(1,m1/(6*px))*(.5+.45*px-u*da/m1));
        if(m2>2*px)f=Math.max(f,Math.min(1,m2/(6*px))*(.5+.45*px-v*da/m2));
        f=Math.min(1,f);const a1=255*lum*(1-f);
        rgba[j*4]=col[0]*a1+10*f;rgba[j*4+1]=col[1]*a1+24*f;rgba[j*4+2]=col[2]*a1+37*f;rgba[j*4+3]=255;
      }
    }
  }
  self.postMessage({w,h,rgba:rgba.buffer},[rgba.buffer]);
};
