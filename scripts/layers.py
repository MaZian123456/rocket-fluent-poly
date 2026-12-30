"""Area-weighted normal layer thickness from actual polyhedral adjacency."""
import re
import numpy as np


def geometry(m, faces):
    off, ids = m.gather(faces)
    x = m.xyz[ids]
    start = off[:-1]
    center = np.add.reduceat(x, start, axis=0)/np.diff(off)[:, None]
    x -= np.repeat(center, np.diff(off), axis=0)
    nxt = np.arange(1, len(ids)+1)
    nxt[off[1:]-1] = start
    vectors = np.add.reduceat(np.cross(x, x[nxt]), start, axis=0)*0.5
    area = np.linalg.norm(vectors, axis=1)
    if np.any(area <= 0):
        raise ValueError("Degenerate face in layer trace")
    return center, area, vectors/area[:, None]


def adjacency(m, cells):
    """Subset cell→face adjacency. Repeated cells at corners are allowed."""
    active = np.zeros(m.nc+1, bool)
    active[cells] = True
    a = np.flatnonzero(active[m.c0])
    b = np.flatnonzero(active[m.c1])
    owners = np.concatenate([m.c0[a], m.c1[b]])
    order = np.argsort(owners, kind="stable")
    neighbors = np.concatenate([a, b])[order]
    starts = np.zeros(m.nc+2, np.int64)
    np.cumsum(np.bincount(owners, minlength=m.nc+1), out=starts[1:])
    return starts, neighbors


def opposite(m, lower, cells, starts, neighbors):
    # A traceable n-gonal prism has n side quads and one disjoint n-gon.
    n = len(lower)
    counts = np.diff(starts[cells[:, None]+[0, 1]], axis=1).ravel()
    base = m.off[lower+1]-m.off[lower]
    candidates = np.flatnonzero(counts == base+2)
    if not len(candidates):
        return candidates, candidates
    k = counts[candidates]
    begin = np.cumsum(k)-k
    rows = np.repeat(candidates, k)
    pos = np.arange(len(rows))+np.repeat(starts[cells[candidates]]-begin, k)
    side = neighbors[pos]
    take = side != lower[rows]
    side, rows = side[take], rows[take]
    size = m.off[side+1]-m.off[side]
    # Test shared node IDs within each column without assuming node order.
    key = len(m.xyz)
    o, ids = m.gather(lower)
    keys = np.repeat(np.arange(n)*key, np.diff(o))+ids
    o, ids = m.gather(side)
    test = np.repeat(rows*key, np.diff(o))+ids
    shared = np.add.reduceat(np.isin(test, keys, kind="sort"), o[:-1])
    is_cap = (size == base[rows]) & (shared == 0)
    is_side = (size == 4) & (shared == 2)
    valid = ((np.bincount(rows[is_cap], minlength=n) == 1)
             & (np.bincount(rows[is_side], minlength=n) == base))
    keep = is_cap & valid[rows]
    return rows[keep], side[keep]


def summarize(area, thickness):
    coverage = []
    distributions = []
    for col in thickness.T:
        ok = np.isfinite(col)
        coverage.append(float(100*area[ok].sum()/area.sum()))
        if not np.any(ok):
            distributions.append(None)
            continue
        idx = np.argsort(col[ok])
        w = np.cumsum(area[ok][idx])
        q = col[ok][idx][np.searchsorted(w, w[-1]*np.array([.05, .5, .95]))]
        distributions.append((1000*q).tolist())
    return dict(wall_faces=len(area), area_m2=float(area.sum()), coverage_pct=coverage,
                weighted_p05_p50_p95_mm=distributions)


def measure(m, count, pattern=None):
    regex = re.compile(pattern) if pattern else None
    selected = [i for i, (bc, name) in enumerate(zip(m.types, m.names))
                if bc == 3 and (not regex or regex.search(name))]
    if not selected:
        raise ValueError("No wall zones matched")
    faces = m.boundary()
    zones = m.zones(faces)
    keep = np.isin(zones, selected)
    faces, zones = faces[keep], zones[keep]
    if not len(faces):
        raise ValueError("No wall faces")
    areas = np.empty(len(faces))
    heights = np.full((len(faces), count), np.nan)
    cells = m.c0[faces]
    active = np.arange(len(faces))
    for level in range(count):
        if not len(active):
            break
        print("Trace layer", level+1, "from", len(active), "faces", flush=True)
        starts, neighbors = adjacency(m, cells)
        for i in range(0, len(faces), 24576):
            s = slice(i, i+24576)
            center, area, normals = geometry(m, faces[s])
            if level == 0:
                areas[active[s]] = area
            ix, top = opposite(m, faces[s], cells[s], starts, neighbors)
            if len(ix):
                delta = geometry(m, top)[0]-center[ix]
                heights[active[i+ix], level] = np.abs(np.einsum("ij,ij->i", delta, normals[ix]))
                faces[i+ix] = top
        del starts, neighbors
        cells = np.where(cells == m.c0[faces], m.c1[faces], m.c0[faces])
        keep = np.isfinite(heights[active, level]) & (cells != 0)
        active, cells, faces = active[keep], cells[keep], faces[keep]
    return {"all": summarize(areas, heights), "by_zone": {
        m.names[z]: summarize(areas[zones == z], heights[zones == z]) for z in selected}}
