"""Geometric and topological checks of the stand-alone NumPy sweep."""
from collections import Counter
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from recess import sweep


def disk():
    theta = np.arange(8) * np.pi / 4
    yz = np.vstack(([0., 0.], np.column_stack((np.cos(theta), np.sin(theta)))))
    points = np.column_stack((np.full(9, 3.), yz + [2., -1.]))
    faces = [[0, 4, 5], [0, 7, 8, 1], [0, 2, 3, 4], [0, 1, 2], [0, 5, 6, 7]]
    return points, faces


class RecessTests(unittest.TestCase):
    def check_mesh(self, mesh, expected_volume, source=None):
        xyz, cap = disk() if source is None else source
        np.testing.assert_array_equal(mesh.points[:len(xyz)], xyz)
        self.assertEqual(len(np.unique(mesh.points, axis=0)), len(mesh.points))
        self.assertEqual(mesh.counts.sum(), len(mesh.nodes))
        self.assertTrue(np.all((mesh.neighbor == -1) == (mesh.zone != "interior")))
        self.assertTrue(np.all(mesh.owner >= 0))
        self.assertTrue(np.all(mesh.owner != mesh.neighbor))
        self.assertEqual(np.sum(mesh.zone == "cap"), len(cap))
        faces = np.split(mesh.nodes, mesh.counts.cumsum()[:-1])
        self.assertEqual([f.tolist() for f in faces[:len(cap)]], cap)
        self.assertEqual(len({tuple(sorted(f)) for f in faces}), len(faces))
        # Every cell must use each edge exactly twice in opposite directions.
        edges = [Counter() for _ in range(mesh.cell_ends[-1])]
        volumes = np.zeros(len(edges))
        for f, i, j in zip(faces, mesh.owner, mesh.neighbor, strict=True):
            p = mesh.points[f] - xyz[0]
            volume = np.cross(p[1:-1], p[2:]).sum(axis=0) @ p[0] / 6
            volumes[i] += volume
            edges[i].update(zip(f, np.roll(f, -1)))
            if j >= 0:
                volumes[j] -= volume
                edges[j].update(zip(np.roll(f, -1), f))
        for cell in edges:
            self.assertTrue(cell)
            self.assertTrue(all(n == cell[b, a] == 1 for (a, b), n in cell.items()))
        self.assertTrue(np.all(volumes > 0))
        self.assertAlmostEqual(volumes.sum(), expected_volume)

    def test_cylinder(self):
        mesh = sweep(*disk(), [0, .5, 2], [1, 1, 1], center=(2, -1))
        self.check_mesh(mesh, 2 * 4 * np.sin(np.pi/4))
        np.testing.assert_array_equal(mesh.cell_ends, [5, 10])
        self.assertEqual(np.sum(mesh.zone == "wall"), 16)
        self.assertEqual(np.sum(mesh.zone == "base"), 5)

    def test_single_face(self):
        xyz, _ = disk()
        source = xyz[1::2], [[0, 1, 2, 3]]
        mesh = sweep(*source, [0, 1], [1, 1], center=(2, -1), offsets=[0, .25])
        self.check_mesh(mesh, 2., source)
        with self.assertRaisesRegex(ValueError, "precision"):
            sweep(*source, [0, 1], [1, 1], center=(2, -1), offsets=[0, 1e-16])

    def test_conical_transition(self):
        depths = np.array([0., .25, .5, 1.])
        radii = 1 - depths / 2
        offsets = np.r_[0., np.cumsum(.05 * 1.5**np.arange(2))]
        mesh = sweep(*disk(), depths, radii, center=(2, -1), offsets=offsets)
        self.check_mesh(mesh, 4 * np.sin(np.pi/4) * (1 + .5 + .5**2) / 3)
        np.testing.assert_array_equal(mesh.cell_ends, [13, 34, 55])
        self.assertEqual(np.sum((mesh.counts == 3) & (mesh.zone == "interior")), 16 + 4)
        self.assertEqual(np.sum(mesh.zone == "base"), 5 + 16)
        yz = mesh.points[mesh.points[:, 0] == 2., 1:] - [2., -1.]
        r = np.sort(np.linalg.norm(yz, axis=1))[1:]
        np.testing.assert_allclose(r, np.repeat(.5 - offsets[::-1] * np.hypot(1., .5), 8))
        given = sweep(*disk(), depths, radii, center=(2, -1), offsets=offsets,
                      slopes=np.full(4, .5))
        np.testing.assert_allclose(mesh.points, given.points)

    def test_invalid_disk(self):
        xyz, faces = disk()
        for bad in ([], faces[:-1], faces + [faces[0]], [faces[0][::-1]] + faces[1:],
                    [[0, 0, 1]], [[0, 1, 9]], [[0., 1., 2.]]):
            with self.subTest(faces=bad), self.assertRaises(ValueError):
                sweep(xyz, bad, [0, 1], [1, 1], center=(2, -1))
        for row, col in ((0, 0), (1, 1), (0, 2)):
            bad = xyz.copy()
            bad[row, col] += 2.
            with self.subTest(node=row, axis=col), self.assertRaises(ValueError):
                sweep(bad, faces, [0, 1], [1, 1], center=(2, -1))

    def test_invalid_stations(self):
        for bad in (dict(center=(0, 0)), dict(depths=[0, 0]), dict(depths=[1, 2]),
                    dict(radii=[1, 0]), dict(radii=[1, np.nan]), dict(slopes=[0]),
                    dict(offsets=[0, .1, .2]), dict(offsets=[0, -.1]),
                    dict(offsets=[0, .75], slopes=[0, 1])):
            args = dict(center=(2, -1), depths=[0, 1], radii=[1, 1])
            with self.subTest(**bad), self.assertRaises(ValueError):
                sweep(*disk(), **(args | bad))


if __name__ == "__main__":
    unittest.main()
