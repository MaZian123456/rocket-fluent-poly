"""Check analytic cylinders and sharp straight edges on a surface in mm."""
import argparse
import json
import math
from pathlib import Path

import numpy as np


def positive(v):
    v = float(v)
    if not math.isfinite(v) or v <= 0:
        raise ValueError("Expected a finite positive length")
    return v


def frame(s):
    a, b = np.asarray([s["a_mm"], s["b_mm"]], float)
    if a.shape != (3,) or not np.isfinite([a, b]).all():
        raise ValueError("Expected two finite 3D points in mm")
    length = positive(np.linalg.norm(b-a))
    return a, (b-a)/length, length


def cylinder(s, xyz, offsets, ids, faces):
    a, u, length = frame(s)
    radius = positive(s["radius_mm"])
    outer = positive(s["selection_radius_mm"])
    if outer <= radius:
        raise ValueError("Select an outer radius beyond the wall to include both signs of error")
    points = xyz-a
    axial = points @ u
    r = np.linalg.norm(points-axial[:, None]*u, axis=1)
    keep = (axial >= -1e-10) & (axial <= length+1e-10) & (r <= outer)
    selected = np.zeros(len(xyz), bool)
    selected[ids[np.repeat(faces, np.diff(offsets))]] = True
    keep &= selected
    full = faces & np.logical_and.reduceat(keep[ids], offsets[:-1])
    if not np.any(full):
        raise ValueError("No complete faces in cylinder window. Check units, zones and axis.")
    center = np.add.reduceat(points[ids], offsets[:-1], axis=0)[full]/np.diff(offsets)[full, None]
    center_r = np.linalg.norm(center-(center @ u)[:, None]*u, axis=1)
    err = r[keep]-radius
    return dict(vertices=len(err), full_faces=int(full.sum()), excluded_zone_vertices=int(selected.sum()-keep.sum()),
                signed_range_mm=[float(err.min()), float(err.max())],
                max_error_mm=float(np.max(np.abs(err))),
                worst_vertex_mm=xyz[keep][np.argmax(np.abs(err))].tolist(),
                axial_extent_mm=[float(axial[keep].min()), float(axial[keep].max())],
                max_center_error_mm=float(np.max(np.abs(center_r-radius))))


def crease_edges(xyz, offsets, ids, faces):
    # A line drawn across coplanar polygons must not pass the sharp-edge test.
    nxt = np.arange(1, len(ids)+1)
    nxt[offsets[1:]-1] = offsets[:-1]
    right = ids[nxt]
    owner = np.repeat(np.arange(len(faces)), np.diff(offsets))
    center = np.add.reduceat(xyz[ids], offsets[:-1], axis=0)/np.diff(offsets)[:, None]
    d = xyz[ids]-center[owner]
    n = np.add.reduceat(np.cross(d, d[nxt]), offsets[:-1], axis=0)
    area = np.linalg.norm(n, axis=1)
    if np.any(area[faces] <= 0):
        raise ValueError("Degenerate selected face")
    n[faces] /= area[faces, None]
    choose = faces[owner]
    keys = np.minimum(ids[choose], right[choose]).astype(np.int64)*len(xyz)+np.maximum(ids[choose], right[choose])
    order = np.argsort(keys)
    k, start, count = np.unique(keys[order], return_index=True, return_counts=True)
    pair = count == 2
    idx = start[pair]
    parent = owner[choose][order]
    cos = np.einsum("ij,ij->i", n[parent[idx]], n[parent[idx+1]])
    angle = np.rad2deg(np.arccos(np.clip(abs(cos), 0, 1)))
    return k[pair]//len(xyz), k[pair]%len(xyz), angle


def line(s, xyz, edges):
    a, u, length = frame(s)
    tol = positive(s["tolerance_mm"])
    angle = positive(s.get("min_angle_deg", 15))
    if angle > 90:
        raise ValueError("min_angle_deg must be in (0,90]")
    left, right, dihedral = edges
    mask = dihedral >= angle-1e-8
    p, q = xyz[left[mask]]-a, xyz[right[mask]]-a
    if not len(p):
        raise ValueError("No two-sided sharp edges in selected zones")
    t0, t1 = p @ u, q @ u
    d0 = np.linalg.norm(p-t0[:, None]*u, axis=1)
    d1 = np.linalg.norm(q-t1[:, None]*u, axis=1)
    lo = np.maximum(np.minimum(t0, t1), 0)
    hi = np.minimum(np.maximum(t0, t1), length)
    valid = (d0 <= tol) & (d1 <= tol) & (hi > lo)
    intervals = sorted(zip(lo[valid], hi[valid]))
    last = covered = 0.
    for begin, end in intervals:
        covered += max(0., end-max(begin, last))
        last = max(last, end)
    # Sample the CAD line in the reverse direction, including BOTH tips.
    count = int(s.get("samples", 101))
    if not 2 <= count <= 10001:
        raise ValueError("Choose from 2 to 10001 samples")
    # An upper bound obtained from one nearby segment prunes remote candidates.
    mid = (p+q)/2
    seed = mid[np.argmin(np.linalg.norm(mid-.5*length*u, axis=1))]
    bound = max(np.linalg.norm(seed), np.linalg.norm(seed-u*length))
    keep = (np.linalg.norm(mid-.5*length*u, axis=1)
            <= bound+.5*length+.5*np.linalg.norm(q-p, axis=1)+tol)
    p, vec = p[keep], (q-p)[keep]
    v2 = np.einsum("ij,ij->i", vec, vec)
    if (v2 <= 0).any():
        raise ValueError("Zero-length edge in selected zone")
    dist = []
    for t in np.linspace(0, length, count):
        diff = t*u-p
        frac = np.clip(np.einsum("ij,ij->i", diff, vec)/v2, 0, 1)
        dist.append(float(np.linalg.norm(diff-frac[:, None]*vec, axis=1).min()))
    return dict(samples=count, max_error_mm=max(dist), worst_station_mm=np.argmax(dist)*length/(count-1),
                coverage_pct=min(100., 100.*covered/length), matched_edges=len(intervals))


def measure(surface, specs):
    names = surface["names"].tolist()
    xyz = surface["xyz"]*1000.
    offsets, ids, zones = [surface[k] for k in ("offsets", "indices", "zone")]
    rows = []
    last, cached = None, None
    for s in specs:
        z = sorted({names.index(n) for n in s["zones"]})
        if not z or not str(s["name"]).strip():
            raise ValueError("Specify a feature name and exact zone names")
        faces = np.isin(zones, z)
        if s["kind"] == "cylinder":
            measures = cylinder(s, xyz, offsets, ids, faces)
        elif s["kind"] == "line":
            if z != last:
                cached = crease_edges(xyz, offsets, ids, faces)
                last = z
            measures = line(s, xyz, cached)
        else:
            raise ValueError("Choose cylinder or line")
        rows.append(dict(name=s["name"], kind=s["kind"], **measures))
    if not rows:
        raise ValueError("No features provided")
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("data", type=Path)
    ap.add_argument("specs", type=Path)
    args = ap.parse_args()
    meta = json.loads((args.data/"metadata.json").read_text(encoding="utf-8"))
    specs = json.loads(args.specs.read_text(encoding="utf-8-sig"))
    with np.load(args.data/"surface.npz", allow_pickle=False) as surface:
        rows = measure(surface, specs)
    with (args.data/"features.json").open("x", encoding="utf-8") as dest:
        json.dump(dict(sha256=meta["sha256"], features=rows), dest, ensure_ascii=False, indent=2, allow_nan=False)
    print("Measured", len(rows), "features")


if __name__ == "__main__":
    main()
