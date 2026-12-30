"""Build a standalone HTML viewer for boundary polygons and actual volume sections."""
import argparse
import base64
import importlib.util
import json
import re
from pathlib import Path
import tempfile
import shutil
import zlib

import numpy as np

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
COLORS = ['#77b6c5','#7ea9d0','#57c3a6','#e4ae66','#a697cd','#84a7b7','#de9078']
HIDE = r'(?i)^(?:far(?:[-_ ]?field)?|outer|freestream)(?:[-_ :]|$)'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def integer(a, name):
    require(a.ndim == 1 and a.dtype.kind in 'iu', f'{name} must be a vector of integers')
    return a.astype(np.int64, copy=False)


def morton(v):
    """Group nearby polygons for local float32 origins and fast cursor picking."""
    lo = v.min(0)
    span = v.max(0) - lo
    z = ((v-lo)*(1023/np.where(span == 0, 1., span))).clip(0, 1023).astype('u4')
    for shift, mask in [(16,0x030000ff),(8,0x0300f00f),(4,0x030c30c3),(2,0x09249249)]:
        z = (z | (z << shift)) & mask
    return z[:,0] | (z[:,1] << 1) | (z[:,2] << 2)


def ears(v, normal):
    """Ear clip an ordered concave face, retaining collinear boundary vertices."""
    axis = int(np.argmax(np.abs(normal)))
    q = v[:, [(axis+1)%3, (axis+2)%3]]
    sign = np.sign(normal[axis])
    eps = np.finfo(float).eps * np.ptp(q, axis=0).max()**2 * 12
    def side(a, b, c):
        x, y = b-a
        d = c-a
        return sign * (x*d[...,1]-y*d[...,0])
    work = list(range(len(v)))
    out = []
    while len(work) >= 3:
        for j in range(len(work)):
            a, b, c = work[j-1], work[j], work[(j+1)%len(work)]
            if side(q[a],q[b],q[c]) <= eps:
                continue
            r = q[[i for i in work if i not in (a,b,c)]]
            if len(r) and ((side(q[a],q[b],r) >= -eps) &
                           (side(q[b],q[c],r) >= -eps) &
                           (side(q[c],q[a],r) >= -eps)).any():
                continue
            out.append((a,b,c))
            work.pop(j)
            break
        else:
            raise ValueError('Cannot triangulate a self-intersecting or degenerate boundary face')
    return np.asarray(out)


def triangulate(x, counts, idx):
    """Use only original perimeter edges for rendering, including concave polygons."""
    starts = np.cumsum(counts, dtype=np.int64)-counts
    for arity in np.unique(counts):
        n = int(arity)
        ids = idx[starts[counts == n,None] + np.arange(n)]
        require(not np.any(np.diff(np.sort(ids,axis=1),axis=1) == 0),
                'Boundary face has repeated vertices')
        v = x[ids]
        fan = np.column_stack([np.zeros(n-2, int),np.arange(1,n-1),np.arange(2,n)])
        order = np.broadcast_to(fan,(len(v),n-2,3)).copy()
        d = v[:,1:]-v[:,:1]
        cross = np.cross(d[:,:-1], d[:,1:])
        normal = cross.sum(1)
        dots = np.einsum('ijk,ik->ij',cross,normal)
        bad = np.flatnonzero(np.min(dots, axis=1) <= 0)
        for row in bad:
            order[row] = ears(v[row], normal[row])
        delta = abs(order[:,:,[1,2,0]]-order[:,:,[2,0,1]])
        edges = (delta == 1) | (delta == n-1)
        require(np.all(edges.sum(axis=(1,2)) == n), 'Lost an original polygon edge')
        mask = (edges[:,:,0]+2*edges[:,:,1]+4*edges[:,:,2]).astype('u1')
        tri = ids[np.arange(len(ids))[:,None,None],order]
        yield tri.reshape(-1,3).astype('<u2'),mask.ravel()


def tiles(xyz, indices, off, rows):
    n = off[rows+1]-off[rows]
    start = np.cumsum(n)-n
    lookup = np.arange(n.sum()) + np.repeat(off[rows]-start,n)
    used, ids = np.unique(indices[lookup],return_inverse=True)
    if len(used) > 65535:
        require(len(rows) > 1, 'Too many vertices on one face')
        for part in np.array_split(rows,2):
            yield from tiles(xyz,indices,off,part)
        return
    x = xyz[used].astype(np.float64)*1000
    lo, hi = x.min(0), x.max(0)
    origin = (lo+hi)/2
    local = (x-origin).astype('<f4')
    require(np.isfinite(local).all(), 'Non-finite surface coordinate')
    tri, mask = zip(*triangulate(x,n,ids.ravel()))
    raw = local.tobytes() + b''.join(t.tobytes() for t in tri) + b''.join(m.tobytes() for m in mask)
    yield dict(nv=len(x),nt=len(ids)-2*len(n),nf=len(rows),o=origin.tolist(),
               half=((hi-lo)/2).tolist()), raw+bytes(-len(raw)%4)


def payload(f, name, raw):
    f.write(f'<script type="application/octet-stream" id="{name}">'.encode())
    f.write(base64.b64encode(zlib.compress(raw,1)))
    f.write(b'</script>\n')


def surface(path, f, hide, plan):
    with np.load(path, allow_pickle=False) as z:
        x, names = z['xyz'], z['names']
        off = integer(z['offsets'], 'offsets')
        idx = integer(z['indices'], 'indices')
        zone = integer(z['zone'], 'zone')
    require(x.ndim == 2 and x.shape[1] == 3 and x.dtype.kind == 'f' and len(x), 'Expected xyz[N,3]')
    require(names.ndim == 1 and names.dtype.kind == 'U' and len(set(names)) == len(names)
            and all(s.strip() for s in names), 'Zone names must be unique Unicode strings')
    require(len(zone) and zone.min() >= 0 and zone.max() < len(names), 'Invalid surface zone')
    require(len(off) == len(zone)+1 and off[0] == 0 and off[-1] == len(idx)
            and np.all(np.diff(off) >= 3), 'Invalid polygon offsets')
    require(idx.min() >= 0 and idx.max() < len(x), 'Invalid boundary vertex index')
    require(np.isfinite(x).all(), 'Non-finite input coordinate')
    pages, records, raw, groups, bounds = [], [], bytearray(), {}, {}
    def flush():
        if raw:
            payload(f, 'tilePage'+str(len(pages)),raw)
            pages.append(dict(bytes=len(raw),tiles=records.copy()))
            raw.clear()
            records.clear()
    for i,name in enumerate(names):
        faces = np.flatnonzero(zone == i)
        if not len(faces):
            continue
        key = 'z'+str(i)
        groups[key] = dict(name=str(name),color=COLORS[i%len(COLORS)],faces=len(faces))
        lo, hi = np.full(3,np.inf), np.full(3,-np.inf)
        order = faces[np.argsort(morton(x[idx[off[faces]]]),kind='stable')]
        for a in range(0,len(order),4096):
            for rec,chunk in tiles(x,idx,off,order[a:a+4096]):
                if len(raw)+len(chunk) > 3200000:
                    flush()
                rec.update(group=key,zone=str(name))
                records.append(rec)
                raw.extend(chunk)
                lo = np.minimum(lo,np.subtract(rec['o'],rec['half']))
                hi = np.maximum(hi,np.add(rec['o'],rec['half']))
        bounds[key] = lo,hi
    flush()
    def view(label,show,dir=(.37,-1,.32),target=None,size=None):
        require(show, 'A view must contain at least one visible zone')
        b = np.asarray([bounds[g] for g in show])
        lo,hi = b[:,0].min(0),b[:,1].max(0)
        half = ((hi-lo)/2).tolist() if size is None and target is None else None
        target = np.asarray(target if target is not None else (lo+hi)/2,float)
        size = float(size if size is not None else np.linalg.norm(hi-lo))
        direction = np.asarray(dir,float)
        require(target.shape == direction.shape == (3,) and np.isfinite([target,direction]).all()
                and np.linalg.norm(direction)>0 and size>0 and np.isfinite(size),'Invalid view')
        return dict(label=str(label),target=target.tolist(),dir=direction.tolist(),size=size,show=show,half=half)
    default = [k for k,g in groups.items() if not re.search(hide,g['name'])] or list(groups)
    full = view('全域',list(groups))
    views = [view('模型总览',default)]
    if len(default)<len(groups):
        views.append(full)
    for item in plan.get('views',[]):
        spec = dict(item)
        show = spec.pop('zones',None)
        if show is not None:
            require(isinstance(show,list) and set(show).issubset({g['name'] for g in groups.values()}),
                    'Unknown or empty zone in view')
            show = [k for k,g in groups.items() if g['name'] in show]
        views.append(view(show=default if show is None else show,**spec))
    return dict(groups=groups,pages=pages,views=views,faces=len(zone),span=full['size']),len(names)


def section(path, f, i, label, zone_count, visible):
    with np.load(path,allow_pickle=False) as z:
        p = z['points'].astype(float,copy=False)
        n,off = z['normal'].astype(float),float(z['offset'].item())
        a,b,zone = (integer(z[k],k) for k in ('c0','c1','zone'))
    require(p.shape == (len(zone),2,3) and len(zone) and a.shape == b.shape == zone.shape,
            f'Invalid or empty section in {path.name}')
    require(n.shape == (3,) and np.isfinite(n).all() and abs(np.linalg.norm(n)-1)<1e-7
            and np.isfinite(p).all() and np.isfinite(off), 'Non-finite section or non-unit normal')
    require(np.all((zone >= -1) & (zone < zone_count)) and np.all((a>=0)&(b>=0)&(a!=b))
            and np.all(((a==0)|(b==0)) == (zone>=0)), 'Section adjacency or zone mismatch')
    require(np.max(abs(p@n-off)) <= max(1e-10, np.max(abs(p))*1e-8),
            f'Segments do not belong to specified plane in {path.name}')
    n = n/np.linalg.norm(n)
    u = np.eye(3)[1 if abs(n[0])>.96 else 0]
    u -= n*np.dot(u,n)
    u /= np.linalg.norm(u)
    v = np.cross(n,u)
    if np.max(abs(n))>1-1e-12 and v[np.argmax(abs(v))]<0:
        v = -v
    xy = (p@np.array([u,v]).T)*1000
    require(np.all(np.any(xy[:,0]!=xy[:,1],axis=1)), 'Zero-length section segment')
    order = np.argsort(zone>=0,kind='stable')
    payload(f,'sectionData'+str(i),xy[order].astype('<f8',copy=False).tobytes())
    box = np.r_[xy.min((0,1)),xy.max((0,1))]
    near = xy[np.isin(zone,visible)]
    focus = None
    if len(near):
        region = np.r_[near.min((0,1)),near.max((0,1))]
        if np.max(region[2:]-region[:2]) < .9*np.max(box[2:]-box[:2]):
            focus = region.tolist()
    return dict(label=str(label),offset=off*1000,normal=n.tolist(),u=u.tolist(),v=v.tolist(),
                count=len(zone),inside=int((zone<0).sum()),box=box.tolist(),focus=focus)


def report_fragment(data):
    """Load the bundled renderer only, even if this file was imported by filename."""
    path = Path(__file__).resolve().with_name('report_html.py')
    if not path.is_file():
        return ''
    spec = importlib.util.spec_from_file_location('_poly_report_html', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.render(data)


def check_sources(data):
    """Prevent reusing unrelated geometry, even if zone IDs happen to match."""
    import hashlib
    path = data/'metadata.json'
    if not path.is_file():
        return
    expected = json.loads(path.read_text(encoding='utf-8-sig')).get('payload_sha256')
    if expected is None:
        return
    actual = {}
    for member in [data/'surface.npz', *sorted(data.glob('cut_*.npz'))]:
        with member.open('rb') as stream:
            actual[member.name] = hashlib.file_digest(stream,'sha256').hexdigest()
    require(actual == expected, 'Surface or cut files changed. Re-extract the current mesh.')


def build(data, output, *, title='多面体网格预览', hide=HIDE, plan=None):
    data,output = Path(data),Path(output)
    plan = plan or {}
    require(output.suffix.lower()=='.html', 'Choose an HTML output file')
    if output.exists():
        raise FileExistsError(output)
    check_sources(data)
    with tempfile.TemporaryFile(dir=output.parent) as stream:
        meta,zones = surface(data/'surface.npz',stream,hide,plan)
        meta.update(title=str(title),unit='mm',cuts=[],sha256='')
        info = data/'metadata.json'
        if info.is_file():
            digest=json.loads(info.read_text(encoding='utf-8-sig')).get('sha256','')
            require(not digest or re.fullmatch('[a-fA-F0-9]{64}',digest), 'Invalid SHA-256')
            meta['sha256']=digest or ''
        visible = [int(k[1:]) for k in meta['views'][0]['show']]
        for path in sorted(data.glob('cut_*.npz')):
            label=plan.get('cuts',{}).get(path.stem,path.stem[4:])
            meta['cuts'].append(section(path,stream,len(meta['cuts']),label,zones,visible))
        template=(ASSETS/'index.html').read_text(encoding='utf8')
        for key,name in [('SOLID','solid.js'),('RASTER','raster.js'),('CUTS','cuts.js')]:
            template=template.replace('<!--'+key+'-->',(ASSETS/name).read_text(encoding='utf8'))
        prefix,suffix=template.split('<!--PAYLOAD-->')
        prefix=prefix.replace('<!--REPORT-->', report_fragment(data))
        cfg=json.dumps(meta,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('<',r'\u003c')
        suffix=suffix.replace('<!--CONFIG-->',cfg)
        stream.seek(0)
        with output.open('xb') as dst:
            dst.write(prefix.encode('utf8'))
            shutil.copyfileobj(stream,dst,1<<20)
            dst.write(suffix.encode('utf8'))
    return meta


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data_dir',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--title',default='多面体网格预览')
    parser.add_argument('--hide',default=HIDE,help='Regex for zones hidden in the initial model view')
    parser.add_argument('--plan',type=Path,help='Optional JSON with views and section labels')
    a=parser.parse_args()
    plan=json.loads(a.plan.read_text(encoding='utf-8-sig')) if a.plan else {}
    meta=build(a.data_dir,a.output,title=a.title,hide=a.hide,plan=plan)
    print(f"{meta['faces']} faces, {len(meta['groups'])} zones, {len(meta['cuts'])} sections")


if __name__=='__main__':
    main()
