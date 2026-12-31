"""Sweep one conformal circular cap into a coaxial recess. No mesh file I/O."""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Sweep:
    """Zero-based face mesh. Each face points out of owner, toward neighbor.

    Split nodes at counts.cumsum()[:-1]. Boundary faces have neighbor = -1.
    zone is cap, wall, base or interior. cell_ends gives cumulative cell counts
    after each axial interval. The first N points and F cap faces preserve the
    supplied order, so their original external identifiers can be reused.
    """
    points: np.ndarray
    counts: np.ndarray
    nodes: np.ndarray
    owner: np.ndarray
    neighbor: np.ndarray
    zone: np.ndarray
    cell_ends: np.ndarray


def _cross(a, b):
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def _disk(yz, faces, radius, tol):
    """Pair opposite half-edges. Order the single free loop by polar angle."""
    rows = []
    for face in faces:
        row = np.asarray(face)
        if (row.ndim != 1 or row.dtype.kind not in "iu" or len(row) < 3
                or row.min() < 0 or row.max() >= len(yz) or len(set(row)) != len(row)):
            raise ValueError("each face needs distinct valid integer vertex indices")
        rows.append(row.astype(np.intp))
    if not rows or len(np.unique(yz, axis=0)) != len(yz):
        raise ValueError("expected a nonempty disk with distinct vertices")
    counts = np.array(list(map(len, rows)))
    nodes = np.concatenate(rows)
    if len(np.unique(nodes)) != len(yz):
        raise ValueError("unused cap vertices")
    ends = counts.cumsum()
    starts = ends - counts
    reverse = np.repeat(starts + ends - 1, counts) - np.arange(len(nodes))
    a, b = nodes, np.roll(nodes, -1)
    b[ends - 1] = a[starts]
    owner = np.repeat(np.arange(len(rows)), counts)
    key = np.minimum(a, b) * len(yz) + np.maximum(a, b)
    order = np.argsort(key)
    first, mult = np.unique(key[order], return_index=True, return_counts=True)[1:]
    if mult.max() > 2 or len(yz) - len(first) + len(rows) != 1:
        raise ValueError("cap must be a manifold disk without holes")
    left = first[mult == 2]
    p, q = order[left], order[left + 1]
    if np.any(a[p] != b[q]):
        raise ValueError("shared edges must have opposite directions")
    edge = order[first[mult == 1]]
    outer = yz[a[edge]]
    edge = edge[np.argsort(np.arctan2(outer[:, 1], outer[:, 0]))]
    rim = a[edge]
    r = np.linalg.norm(yz[rim], axis=1)
    if (len(rim) < 3 or not np.array_equal(b[edge], np.roll(rim, -1))
            or np.any(_cross(yz[rim], yz[b[edge]]) <= 0)
            or np.any(abs(r - radius) > tol)):
        raise ValueError("expected one circular rim oriented about +X")

    # Only downstream rings are projected onto exact circles. Check both
    # cross sections for folded faces before applying positive uniform scales.
    unit = yz[rim] / r[:, None]
    template = yz / r.mean()
    template[rim] = unit
    for coord in (yz, template):
        mean = np.add.reduceat(coord[a], starts, axis=0) / counts[:, None]
        u, v = coord[a] - mean[owner], coord[b] - mean[owner]
        cross = _cross(u, v)
        angles = np.arctan2(cross, (u * v).sum(axis=1))
        if np.any(cross <= 0) or not np.allclose(np.add.reduceat(angles, starts), 2*np.pi):
            raise ValueError("each face needs a simple positive fan about its vertex mean")
    return (counts, nodes, nodes[reverse], template, rim, owner[edge],
            a[p], b[p], owner[p], owner[q])


def sweep(points, faces, depths, radii, *, center=(0., 0.), offsets=(0.,),
          slopes=None, tol=1e-8):
    """Sweep from the opening (+X outward) toward -X, in one length unit.

    points: N x 3 cap coordinates. faces: iterable of +X-oriented polygons
    using local zero-based indices. Each must admit a positive triangle fan
    from its vertex mean. center is (Y,Z); tol is absolute for plane and rim.
    depths: strictly increasing stations from zero. radii: outer radius at
    each station. slopes: dr/dx there (default: station finite differences).
    offsets: cumulative inward normal distances starting at zero. For L layers
    use np.r_[0, np.cumsum(first * growth**np.arange(L))]. Each interval adds
    at most one band with triangular ends until all bands are active. At a
    fixed X, the radial offset is normal distance times hypot(1, dr/dx).
    """
    xyz, c, d, r, h = [np.asarray(v, dtype=float) for v in
                       (points, center, depths, radii, offsets)]
    if (not np.isfinite(tol) or tol < 0 or c.shape != (2,) or xyz.ndim != 2
            or xyz.shape[1] != 3 or len(xyz) < 3
            or not all(np.isfinite(v).all() for v in (xyz, c, d, r, h))):
        raise ValueError("expected finite 3D points, YZ center and nonnegative tolerance")
    if (d.ndim != 1 or len(d) < 2 or h.ndim != 1 or not 1 <= len(h) <= len(d)
            or any(v[0] != 0 or np.any(np.diff(v) <= 0) for v in (d, h))):
        raise ValueError("depths and offsets must increase from zero, one interval per new layer")
    if r.shape != d.shape or np.any(r <= 0):
        raise ValueError("each station needs a positive radius")
    g = np.gradient(r, -d) if slopes is None else np.asarray(slopes, dtype=float)
    if g.shape != r.shape or not np.isfinite(g).all():
        raise ValueError("expected one finite dr/dx per station")
    x = xyz[0, 0] - d
    if (np.ptp(xyz[:, 0]) > tol or xyz[:, 0].min() <= x[1]
            or not np.isfinite(x).all() or np.any(np.diff(x) >= 0)):
        raise ValueError("expected planar cap and distinct downstream stations")
    (sizes, ids, back, template, rim, border, a, b, left, right) = _disk(
        xyz[:, 1:] - c, faces, r[0], tol)
    nv, nf, nr = len(xyz), len(sizes), len(rim)
    blocks, ends = [], []
    vertices = [xyz]
    top = np.arange(nv)
    rings = top[rim][None, :]
    npoint, ncell = nv, 0

    def add(nodes, owner, neighbor=-1, zone="interior", counts=None):
        if counts is None:
            counts = np.full(len(owner), nodes.shape[1])
        blocks.append((counts, nodes.ravel(), owner, np.broadcast_to(neighbor, owner.shape),
                       np.full(len(owner), zone, dtype="U8")))

    add(ids, np.arange(nf), zone="cap", counts=sizes)
    for k in range(1, len(d)):
        m = min(k, len(h) - 1)
        radii_k = r[k] - h[:m + 1] * np.hypot(1., g[k])
        # A tiny gap distinct in local coordinates may round away on translation.
        resolution = np.spacing(np.max(abs(c)) + r[k])
        if np.any(-np.diff(radii_k, append=0.) <= resolution):
            raise ValueError("layers collapse at coordinate precision or cross the axis")
        # The last ring belongs to the core, so no coincident copies are made.
        low = npoint + np.arange(nv)
        extra = npoint + nv + np.arange(m * nr).reshape(m, nr)
        lower = np.vstack((extra, low[rim]))
        yz = np.vstack((template * radii_k[-1],
                        (radii_k[:-1, None, None] * template[rim]).reshape(-1, 2)))
        vertices.append(np.column_stack((np.full(len(yz), x[k]), yz + c)))
        npoint += len(yz)
        core = ncell + np.arange(nf)
        bands = ncell + nf + np.arange(m * nr).reshape(m, nr)
        ncell += nf + m * nr
        ends.append(ncell)
        add(np.column_stack((top[a], low[a], low[b], top[b])), core[left], core[right])
        final = k == len(d) - 1
        add(low[back], core, -1 if final else ncell + np.arange(nf),
            "base" if final else "interior", sizes)
        for j in range(m + 1):
            u, v = rings[min(j, len(rings) - 1)], lower[j]
            add(np.column_stack((u, v, np.roll(v, -1), np.roll(u, -1))),
                core[border] if j == m else bands[j], bands[j-1] if j else -1,
                "interior" if j else "wall")
            if j == m:
                break
            w = lower[j+1]
            # A new band's two upstream vertices coincide. Emit a triangle.
            side = (u, rings[j+1], w, v) if j+1 < len(rings) else (u, w, v)
            add(np.column_stack(side), bands[j], np.roll(bands[j], 1))
            add(np.column_stack((v, w, np.roll(w, -1), np.roll(v, -1))), bands[j],
                -1 if final else ncell + nf + j * nr + np.arange(nr),
                "base" if final else "interior")
        top, rings = low, lower
    return Sweep(np.vstack(vertices), *(np.concatenate(col) for col in zip(*blocks)),
                 np.array(ends))
