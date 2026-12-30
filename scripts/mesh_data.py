"""Read one Fluent HDF5 mesh, keep the original faces, and cut actual cells.

All exported coordinates and plane offsets are in metres. Only geometry is
read. No Fluent settings, solution fields or user directory names are copied.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

import h5py
import numpy as np

UINT_LIMIT = 2**32
BATCH = 250_000


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def data_ranges(group, count, length=len, *, sparse=False):
    """Sort by global 1-based IDs. c1 may be absent on exterior face blocks."""
    cursor = 0
    for obj in sorted(group.values(), key=lambda a: int(a.attrs["minId"].item())):
        lo = int(obj.attrs["minId"].item()) - 1
        hi = int(obj.attrs["maxId"].item())
        check(cursor <= lo < hi <= count and hi-lo == length(obj), f"Invalid ID range in {obj.name}")
        check(sparse or cursor == lo, f"Gap in {obj.name}")
        yield lo, hi, obj
        cursor = hi
    check(sparse or cursor == count, f"Truncated {group.name}")


def integers(ds, upper):
    # Check before casting. HDF5 integer narrowing can silently saturate.
    check(ds.ndim == 1 and ds.dtype.kind in "iu", f"Not a list of IDs in {ds.name}")
    for i in range(0, len(ds), 4_000_000):
        part = ds[i:i+4_000_000]
        check(int(part.min()) >= 0 and int(part.max()) <= upper, f"ID out of range in {ds.name}")
        yield i, part


def scalar_text(ds):
    return np.asarray(ds[()]).item().decode("utf-8", errors="replace")


@dataclass
class Mesh:
    xyz: np.ndarray      # xyz[0] unused, coordinates in metres
    off: np.ndarray      # 0-based CSR offsets
    ids: np.ndarray      # 1-based node numbers in Fluent face order
    c0: np.ndarray
    c1: np.ndarray
    nc: int
    names: list
    ends: np.ndarray
    types: np.ndarray
    scale: float

    @property
    def nf(self):
        return len(self.c0)

    def boundary(self):
        return np.flatnonzero(self.c1 == 0)

    def zones(self, face):
        return np.searchsorted(self.ends, face, side="right")

    def gather(self, face):
        """Return the nodes of an arbitrary set of faces in CSR order."""
        start = self.off[face].astype(np.int64)
        counts = self.off[face+1] - start
        s = np.empty(len(face)+1, np.int64)
        s[0] = 0
        np.cumsum(counts, out=s[1:])
        at = np.arange(s[-1]) + np.repeat(start-s[:-1], counts)
        return s, self.ids[at]

    @classmethod
    def load(cls, path, scale=None):
        with h5py.File(path, "r") as h:
            check("meshes" in h and list(h["meshes"]) == ["1"], "Expected one volume mesh /meshes/1")
            m = h["meshes/1"]
            if scale is None:
                var = h.get("settings/Cortex Variables")
                text = scalar_text(var) if var is not None else ""
                values = re.findall(r"meshing-to-solver-scaling-factor\s+([-+.0-9eE]+)", text)
                check(values, "Unknown coordinate units. Check solver extents and supply --scale.")
                scale = float(values[-1])
            check(np.isfinite(scale) and scale > 0, "Scale must be positive")
            fz = m["faces/zoneTopology"]
            names = scalar_text(fz["name"]).rstrip(";").split(";")
            order = np.argsort(fz["minId"][:])
            types = fz["zoneType"][:][order]
            ends = fz["maxId"][:][order].astype(np.int64)
            starts = fz["minId"][:][order].astype(np.int64)-1
            check(len(names) == len(ends) and len(set(names)) == len(names), "Ambiguous face names")
            check(np.array_equal(starts, np.r_[0, ends[:-1]]) and np.all(ends > starts),
                  "Non-contiguous face zone IDs")
            names = [names[i] for i in order]
            nf = int(ends[-1])
            nv = int(m["nodes/zoneTopology/maxId"][:].max())
            nc = int(m["cells/zoneTopology/maxId"][:].max())
            fn = m["faces/nodes"]
            total = sum(len(g["nodes"]) for g in fn.values())
            check(min(nf, nv, nc) > 0 and max(nf, nv, nc, total) < UINT_LIMIT,
                  "Requires a volume mesh with 32-bit connectivity and offsets")
            print(f"{nc:,} cells, {nf:,} faces. Resident arrays {(24*nv+12*nf+4*total)/2**30:.2f} GiB before scratch.")
            xyz = np.zeros((nv+1, 3), dtype=np.float64)
            for lo, hi, ds in data_ranges(m["nodes/coords"], nv):
                check(ds.shape == (hi-lo, 3), "Expected 3D coordinates")
                ds.read_direct(xyz, dest_sel=np.s_[lo+1:hi+1])
                xyz[lo+1:hi+1] *= scale
                check(np.isfinite(xyz[lo+1:hi+1]).all(), "Nonfinite node")
            c0 = np.zeros(nf, np.uint32)
            c1 = np.zeros_like(c0)
            for label, cells in [("c0", c0), ("c1", c1)]:
                if label == "c1" and "faces/c1" not in m:
                    continue
                for lo, hi, ds in data_ranges(m["faces/"+label], nf, sparse=label=="c1"):
                    for i, block in integers(ds, nc):
                        cells[lo+i:lo+i+len(block)] = block
            check(c0.min() > 0 and not np.any(c0 == c1), "Invalid face owners")
            for lo, hi, bc in zip(starts, ends, types):
                if bc == 2:
                    check(c1[lo:hi].min() > 0, "Missing second cells in interior")
                else:
                    check(c1[lo:hi].max() == 0, "Two-sided special boundary requires separate handling")
            ids = np.empty(total, np.uint32)
            off = np.zeros(nf+1, np.uint32)
            pos = 0
            for lo, hi, g in data_ranges(fn, nf, lambda obj: len(obj["nnodes"])):
                n = g["nnodes"][:]
                check(n.ndim == 1 and n.dtype.kind in "iu" and n.min() >= 3
                      and n.sum(dtype=np.int64) == len(g["nodes"]), "Invalid face polygon sizes")
                np.cumsum(n, dtype=np.uint32, out=off[lo+1:hi+1])
                off[lo+1:hi+1] += pos
                for i, block in integers(g["nodes"], nv):
                    check(block.min() >= 1, "Zero node ID")
                    ids[pos+i:pos+i+len(block)] = block
                pos += len(g["nodes"])
            check(int(off[-1]) == total and np.all(off[1:] > off[:-1]), "Invalid face offsets")
        return cls(xyz, off, ids, c0, c1, nc, names, ends, types, scale)


def skin(mesh, folder):
    face = mesh.boundary()
    check(len(face), "No external boundary")
    zones, local = np.unique(mesh.zones(face), return_inverse=True)
    names = np.array([mesh.names[i] for i in zones])
    lookup = np.full(len(mesh.names), -1, dtype=np.int32)
    lookup[zones] = np.arange(len(zones))
    offsets, nodes = mesh.gather(face)
    vertices, indices = np.unique(nodes, return_inverse=True)
    xyz = mesh.xyz[vertices]
    np.savez(folder/"surface.npz", xyz=xyz, offsets=offsets, indices=indices.ravel(),
             zone=local.ravel(), names=names)
    return lookup, names, {"vertices": len(vertices), "polygons": len(face),
                           "min_m": xyz.min(0).tolist(), "max_m": xyz.max(0).tolist(),
                           "zone_faces": dict(zip(names.tolist(), np.bincount(local.ravel()).tolist()))}


def plane_spec(spec):
    # NAME,NX,NY,NZ,D. D is signed distance along the normal, normalized here.
    fields = spec.split(",")
    check(len(fields) == 5 and re.fullmatch("[a-zA-Z0-9_-]+", fields[0]), "Use NAME,NX,NY,NZ,D")
    params = np.array(fields[1:], float)
    norm = np.linalg.norm(params[:3])
    check(np.isfinite(params).all() and np.isfinite(norm) and norm > 0, "Invalid cut plane")
    return fields[0], params[:3]/norm, float(params[3])


def multiple_hits(mesh, face, hits, dist):
    """For planar concave faces pair by position, not by the start of the ring."""
    axis = int(np.argmax(np.ptp(hits, axis=0)))
    ordered = hits[np.argsort(hits[:, axis])]
    span = ordered[-1]-ordered[0]
    length = np.linalg.norm(span)
    check(length > 0, "Degenerate multicut")
    delta = np.linalg.norm(np.cross(ordered-ordered[0], span/length), axis=1)
    if delta.max() < max(1e-13, 1e-9*length):
        return ordered.reshape(-1, 2, 3), False
    # A warped face has no unique interior. Intersect its display triangulation.
    from preview import triangulate
    ring = mesh.ids[mesh.off[face]:mesh.off[face+1]]
    check(len(ring) <= 65535, "Multicut polygon too large")
    triangles, _ = next(triangulate(mesh.xyz[ring], np.array([len(ring)]), np.arange(len(ring))))
    pieces = []
    for tri in ring[triangles]:
        pair = []
        for a, b in zip(tri, np.roll(tri, 1)):
            u, v = min(a,b), max(a,b)
            if (dist[u] < 0) != (dist[v] < 0):
                t = dist[u]/(dist[u]-dist[v])
                pair.append(mesh.xyz[u]+(mesh.xyz[v]-mesh.xyz[u])*t)
        if pair:
            check(len(pair) == 2, "Ambiguous triangle cut")
            pieces.append(pair)
    check(pieces, "Empty multicut")
    return np.array(pieces), True


def section(mesh, folder, plane, lookup, names):
    """Intersect original face rings, visiting each physical face once."""
    label, normal, offset = plane
    dist = mesh.xyz @ normal
    dist -= offset
    check(np.isfinite(dist).all(), "Nonfinite plane distances")
    near = 16*np.finfo(float).eps*max(1., abs(offset), abs(dist.min()), abs(dist.max()))
    face_ids, segments = [], []
    multi = warped = 0
    for first in range(0, mesh.nf, BATCH):
        off = mesh.off[first:first+BATCH+1]
        ids = mesh.ids[off[0]:off[-1]]
        loc = (off - off[0]).astype(np.int64)
        d = dist[ids]
        check(not np.any(np.abs(d) < near),
              f"{label} goes through mesh vertices. Offset it slightly, record the new offset and rerun.")
        signs = d < 0
        crossings = signs != np.roll(signs, 1)
        crossings[loc[:-1]] = signs[loc[:-1]] != signs[loc[1:]-1]
        ends = np.flatnonzero(crossings)
        if not len(ends):
            continue
        f = np.searchsorted(loc, ends, side="right")-1
        check(np.all(f[::2] == f[1::2]), "Unpaired plane crossings")
        repeated = np.unique(f[::2][np.diff(f[::2], prepend=-1) == 0])
        starts = np.where(ends == loc[f], loc[f+1]-1, ends-1)
        a, b = ids[starts], ids[ends]
        # Sort edge IDs to ensure shared intersections are bit-identical.
        u, v = np.minimum(a, b), np.maximum(a, b)
        t = dist[u]/(dist[u]-dist[v])
        hits = mesh.xyz[u]+(mesh.xyz[v]-mesh.xyz[u])*t[:, None]
        if len(repeated):
            multi += len(repeated)
            for row in repeated:
                sl = slice(np.searchsorted(f, row), np.searchsorted(f, row, side="right"))
                pieces, approx = multiple_hits(mesh, first+row, hits[sl], dist)
                warped += int(approx)
                segments.append(pieces)
                face_ids.append(np.full(len(pieces), first+row, dtype=np.int64))
            keep = ~np.isin(f, repeated)
            f, hits = f[keep], hits[keep]
        segments.append(hits.reshape(-1, 2, 3))
        face_ids.append(first+f[::2])
    check(segments, f"Plane {label} has no intersections")
    points = np.concatenate(segments)
    face = np.concatenate(face_ids)
    check(not np.any(np.all(points[:, 0] == points[:, 1], axis=1)), "Zero length section segment")
    np.savez(folder/f"cut_{label}.npz", points=points, normal=normal, offset=offset,
             zone=lookup[mesh.zones(face)], c0=mesh.c0[face].astype(np.int64),
             c1=mesh.c1[face].astype(np.int64), names=names)
    return {"normal": normal.tolist(), "offset_m": offset, "segments": len(face),
            "multicut_faces": multi, "triangulated_multicut_faces": warped,
            "plane_error_m": float(np.max(np.abs(points @ normal-offset)))}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mesh", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--scale", type=float, help="Convert source coordinates to m, e.g. 0.001 for mm")
    p.add_argument("--cut", action="append", default=[], help="NAME,NX,NY,NZ,D; D in m. Repeatable.")
    p.add_argument("--layers", type=int, default=0, help="Trace prism-like layers on wall faces")
    p.add_argument("--walls", help="Regular expression matching wall names for layer tracing")
    args = p.parse_args()
    planes = list(map(plane_spec, args.cut))
    check(len({n.lower() for n, _, _ in planes}) == len(planes), "Duplicate plane name")
    check(args.layers >= 0, "Layer count cannot be negative")
    folder = args.output
    check(not folder.exists() or not any(folder.iterdir()), "Choose a new or empty data folder")
    folder.mkdir(parents=True, exist_ok=True)
    stat = args.mesh.stat()
    with args.mesh.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
    mesh = Mesh.load(args.mesh, args.scale)
    lookup, names, surf = skin(mesh, folder)
    meta = dict(sha256=digest, cells=mesh.nc, faces=mesh.nf, scale_to_m=mesh.scale,
                surface=surf, cuts={})
    for plane in planes:
        meta["cuts"][plane[0]] = section(mesh, folder, plane, lookup, names)
        print(plane[0], meta["cuts"][plane[0]])
    if args.layers:
        from layers import measure
        meta["layers"] = measure(mesh, args.layers, args.walls)
        print("Layer coverage", meta["layers"]["all"]["coverage_pct"])
    meta["payload_sha256"] = {}
    for member in [folder/"surface.npz", *sorted(folder.glob("cut_*.npz"))]:
        with member.open("rb") as src:
            meta["payload_sha256"][member.name] = hashlib.file_digest(src, "sha256").hexdigest()
    after = args.mesh.stat()
    check((stat.st_mtime_ns, stat.st_size) == (after.st_mtime_ns, after.st_size), "Source changed while reading")
    (folder/"metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2, allow_nan=False),
                                        encoding="utf-8")
    print("Source SHA-256", digest)


if __name__ == "__main__":
    main()
