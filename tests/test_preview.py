"""Synthetic regression for polygon edges, section payloads and optional browser controls."""
import base64
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import preview


def sample(folder):
    """Two unit prisms sharing the central plane. Coordinates are supplied in metres."""
    xyz=np.array([[x,y,z] for x in (-1,0,1) for y in (-1,1) for z in (-1,1)],float)*.001
    faces=[[0,1,3,2],[8,10,11,9]]
    zones=[0,0]
    for i in (0,4):
        faces.extend([[i+j for j in ids] for ids in ([0,4,5,1],[2,3,7,6],[1,5,7,3],[0,2,6,4])])
        zones.extend([0,0,1,2])
    np.savez(folder/'surface.npz',xyz=xyz,offsets=np.arange(11)*4,
             indices=np.ravel(faces),zone=zones,names=['sides','front','back'])
    corners=np.array([[-1,-1,0],[1,-1,0],[1,1,0],[-1,1,0],[0,-1,0],[0,1,0]],float)*.001
    seg=corners[[[0,4],[4,1],[1,2],[2,5],[5,3],[3,0],[4,5]]]
    np.savez(folder/'cut_middle.npz',points=seg,normal=[0.,0.,1.],offset=0.,
             c0=[1,2,2,2,1,1,1],c1=[0,0,0,0,0,0,2],zone=[0,0,0,0,0,0,-1])
    return seg


BROWSER_TEST = """
<script>
const report=document.createElement('output');report.id='orbitReport';document.body.append(report);
window.onerror=(msg)=>{report.textContent='Error '+msg};
report.textContent='Waiting for surface';
const check=(v,s)=>{if(!v)throw Error(s)};
function twice(x,y){
  const b=stage.getBoundingClientRect();
  stage.dispatchEvent(new MouseEvent('dblclick',{button:0,clientX:x+b.left+stage.clientLeft,clientY:y+b.top+stage.clientTop}));
}
const first=setInterval(()=>{
  if(!ready)return;
  clearInterval(first);
  try{
    const panel=document.querySelector('details');
    check(panel&&!panel.open,'report collapsed');
    panel.querySelector('summary').click();
    check(panel.open&&panel.clientHeight<window.innerHeight*.33,'report height');
    check(panel.scrollHeight>panel.clientHeight,'report expected to scroll');
    panel.scrollTop=100;check(panel.scrollTop>0,'report scroll');
    panel.querySelector('summary').click();check(!panel.open,'report close');
    resize();select(1);
    const x=Math.round(w/2+camera.k*.25),y=Math.round(h/2-camera.k*.2);
    const zoom0=camera.k;
    twice(x,y);updateLabels();
    const hit=camera.o.slice(),left=$('pivot3').style.left,top=$('pivot3').style.top;
    check(Math.abs(hit[2]-1)<1e-5&&pivot,'front hit');
    check(camera.k===zoom0&&Math.abs(w/2+camera.sx-x)<1.6&&Math.abs(h/2+camera.sy-y)<1.6,
          'instant view '+[w,h,camera.sx,camera.sy,x,y,zoom0,camera.k,stage.clientWidth,stage.clientHeight]);
    const before=sub([0,0,0],camera.o);
    check(Math.abs(dot(before,camera.r)*camera.k+camera.sx)<1e-6,'jump');
    twice(2,2);check(camera.o.every((v,i)=>v===hit[i]),'miss moved camera');
    rotate(.52,.16);updateLabels();
    check(camera.o.every((v,i)=>v===hit[i]),'orbit moved');
    check($('pivot3').style.top===top&&$('pivot3').style.left===left,'marker moved');
    select(1);boxes.get('z1').click();twice(x,y);check(Math.abs(camera.o[2]+1)<1e-5,'hidden group');
    select(1);twice(x,y);zoom(1.3);check(camera.k>zoom0,'scale');
    $('sectionMode').click();
    report.textContent='Waiting for section';
    const wait=setInterval(()=>{
      if(!$('section').dataset.frame){
        report.textContent='Waiting for section '+$('cutBusy').textContent+' '+$('cutBusy').hidden;
        return;
      }
      clearInterval(wait);
      try{
        check(!pane3&&$('solidPanel').hidden,'mode');
        const c=$('slice'),v=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
        check(v.some(x=>x!==0),'empty section');
        $('surfaceMode').click();check(pane3&&pivot,'lost pivot');
        $('reset3').click();check(!pivot,'reset');
        report.textContent='PASS '+(gpu?'WebGL2':'CPU');
      }catch(e){report.textContent=e.stack}
    },50);
  }catch(e){report.textContent=e.stack}
},50);
</script>
"""


class TestPreview(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.page=self.root/'viewer.html'
        self.seg=sample(self.root)

    def test_concave_polygon(self):
        x=np.array([[0,0,0],[2,0,0],[2,2,0],[1,.6,0],[0,2,0]],float)
        tri,mask=next(preview.triangulate(x,np.array([5]),np.arange(5)))
        self.assertEqual(len(tri),3)
        edges=Counter()
        for face,m in zip(tri,mask):
            for j in range(3):
                if int(m)&(1<<j):
                    edges[tuple(sorted([face[(j+1)%3],face[(j+2)%3]]))]+=1
        self.assertEqual(edges,Counter(tuple(sorted((i,(i+1)%5))) for i in range(5)))

    def test_html_and_sections(self):
        (self.root/'metadata.json').write_text(json.dumps({'sha256':'1'*64}),encoding='utf8')
        info=preview.build(self.root,self.page,title='a</script>b')
        self.assertEqual(info['faces'],10)
        self.assertEqual(info['sha256'],'1'*64)
        self.assertEqual(info['cuts'][0]['inside'],1)
        text=self.page.read_text(encoding='utf8')
        self.assertNotIn('a</script>b',text)
        self.assertIn('双击确定旋转中心',text)
        self.assertNotIn('<!--REPORT-->',text)
        def decode(tag):
            blob=re.search(r'id="'+tag+r'">([A-Za-z0-9+/=]+)</script>',text)[1]
            return zlib.decompress(base64.b64decode(blob))
        seg=np.frombuffer(decode('sectionData0'),'<f8').reshape(-1,2,2)
        np.testing.assert_allclose(seg,np.roll(self.seg[:,:,:2],1,axis=0)*1000)
        raw=decode('tilePage0')
        self.assertEqual(len(raw),info['pages'][0]['bytes'])
        self.assertEqual(sum(t['nt'] for t in info['pages'][0]['tiles']),20)
        with self.assertRaises(FileExistsError):
            preview.build(self.root,self.page)

    def test_guards(self):
        cut=self.root/'cut_middle.npz'
        with np.load(cut,allow_pickle=False) as z:
            bad=dict(z)
        bad['offset']=.01
        np.savez(cut,**bad)
        with self.assertRaises(ValueError):
            preview.build(self.root,self.page)
        self.assertFalse(self.page.exists())
        cut.unlink()
        with np.load(self.root/'surface.npz',allow_pickle=False) as z:
            bad=dict(z)
        bad['indices'][3]=-1
        np.savez(self.root/'surface.npz',**bad)
        with self.assertRaises(ValueError):
            preview.build(self.root,self.page)
        self.assertFalse(self.page.exists())

    @unittest.skipUnless(os.environ.get('PREVIEW_BROWSER'),'Set PREVIEW_BROWSER for browser regression')
    def test_browser(self):
        digest='2'*64
        (self.root/'metadata.json').write_text(json.dumps({'sha256':digest,'cells':2}),encoding='utf8')
        features=[{'name':'Feature '+str(i),'max_error_mm':.001} for i in range(30)]
        (self.root/'features.json').write_text(json.dumps({'sha256':digest,'features':features}),encoding='utf8')
        preview.build(self.root,self.page,plan={'views':[{'label':'Front','dir':[0,0,1]}]})
        page=self.root/'test.html'
        # Headless virtual clocks can stop compositor callbacks while workers run.
        source=self.page.read_text(encoding='utf8').replace(
            '<head>', '<head><script>window.requestAnimationFrame=cb=>setTimeout(cb,16)</script>')
        page.write_text(source.replace('</body>',BROWSER_TEST+'</body>'),encoding='utf8')
        for mode,extra in [('default',[]),('software',['--disable-webgl'])]:
            args=[os.environ['PREVIEW_BROWSER'],'--headless=new','--no-first-run','--no-default-browser-check',
                  '--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND',
                  '--window-size=1152,768','--virtual-time-budget=8500',
                  '--user-data-dir='+str(self.root/mode),*extra,'--dump-dom',page.as_uri()]
            r=subprocess.run(args,capture_output=True,timeout=60,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            m=re.search(r'<output id="orbitReport">(.*?)</output>',r.stdout.decode('utf8','replace'),re.S)
            result=m[1] if m else ''
            self.assertTrue(result.startswith('PASS '), result or r.stderr.decode('utf8','replace')[-900:])
            if extra:
                self.assertEqual(result,'PASS CPU')
            print(mode,result)


if __name__=='__main__':
    unittest.main(verbosity=2)
