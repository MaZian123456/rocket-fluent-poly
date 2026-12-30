"""Small synthetic control volume with three known layers and two interior faces."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import h5py
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from mesh_data import Mesh, skin, section, plane_spec
import features
import layers
import report_html
import verify


def fixture(path):
    xyz = [[x, y, z] for z in (0., .2, .44, .728) for x, y in
           [(-1.,-1.), (1.,-1.), (1.,1.), (-1.,1.)]]
    rings = [[4*i+j+1 for j in range(4)] for i in range(4)]
    faces = [rings[1][::-1], rings[2][::-1], rings[0], rings[3][::-1]]
    owners = [1, 2, 1, 3]
    for i in range(3):
        for j in range(4):
            faces.append([rings[i][j-1], rings[i+1][j-1], rings[i+1][j], rings[i][j]])
            owners.append(i+1)
    with h5py.File(path, "w") as h:
        h["settings/Cortex Variables"] = [b"(meshing-to-solver-scaling-factor 0.001)"]
        m = h.create_group("meshes/1")
        m["cells/zoneTopology/maxId"] = [3]
        m["nodes/zoneTopology/maxId"] = [16]
        m["faces/zoneTopology/minId"] = [4,1,3,5]
        m["faces/zoneTopology/maxId"] = [4,2,3,16]
        m["faces/zoneTopology/zoneType"] = [9,2,3,9]
        m["faces/zoneTopology/name"] = [b"top;inside;base;side"]
        m["nodes/coords/1"] = xyz
        m["faces/c0/1"] = owners
        m["faces/c1/1"] = [2,3]
        for key, a, b in [("nodes/coords/1",1,16),("faces/c0/1",1,16),("faces/c1/1",1,2)]:
            m[key].attrs.update(minId=a,maxId=b)
        for j, a, b in [(1,1,7),(2,8,16)]:
            g = m.create_group(f"faces/nodes/{j}")
            g.attrs.update(minId=a, maxId=b)
            g["nnodes"] = [4]*(b+1-a)
            g["nodes"] = np.ravel(faces[a-1:b])


class MeshTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        self.h5 = self.folder/"example.msh.h5"
        fixture(self.h5)
        self.m = Mesh.load(self.h5)
        self.lookup, self.names, self.surf = skin(self.m,self.folder)

    def test_layers(self):
        rows = layers.measure(self.m, 4, "^base$")["all"]
        self.assertEqual(rows["coverage_pct"], [100,100,100,0])
        np.testing.assert_allclose([v[1] for v in rows["weighted_p05_p50_p95_mm"][:3]],[.2,.24,.288])
        self.assertAlmostEqual(rows["area_m2"],4e-6)

    def test_segments(self):
        plane = plane_spec("middle,0,2,0,0")
        detail = section(self.m,self.folder,plane,self.lookup,self.names)
        self.assertEqual(detail["segments"],10)
        with np.load(self.folder/"cut_middle.npz") as cut:
            self.assertEqual(sum(cut["zone"] == -1),2)
            self.assertEqual(sum(cut["c1"] == 0),8)
            np.testing.assert_allclose(cut["points"][:,:,1],0,atol=1e-15)
        with self.assertRaisesRegex(ValueError,"vertices"):
            section(self.m,self.folder,plane_spec("bad,0,0,1,.0002"),self.lookup,self.names)
        with self.assertRaises(ValueError):
            plane_spec("../file,0,1,1,1")

    def test_concave_section_never_spans_gap(self):
        xyz = np.array([[0,0,0],[3,0,0],[3,3,0],[2,3,0],[2,1,0],[1,1,0],[1,3,0],[0,3,0]],float)
        for r in range(len(xyz)):
            m = Mesh(np.vstack([np.zeros(3),xyz]), np.array([0,8]), np.roll(np.arange(1,9),r),
                     np.array([1]),np.array([0]),1,["u"],np.array([1]),np.array([3]),1.0)
            section(m,self.folder,plane_spec("u,0,1,0,2"),np.array([0]),np.array(["u"]))
            with np.load(self.folder/"cut_u.npz") as z:
                np.testing.assert_allclose(z["points"][:,:,0],[[0,1],[2,3]])
        m.xyz[4,2] = .1
        result = section(m,self.folder,plane_spec("u,0,1,0,2"),np.array([0]),np.array(["u"]))
        self.assertEqual(result["triangulated_multicut_faces"],1)

    def test_cylinder_and_edge(self):
        with np.load(self.folder/"surface.npz") as surface:
            args = [dict(name="shaft",kind="cylinder",zones=["side"],a_mm=[0,0,0],b_mm=[0,0,.8],
                         radius_mm=2**.5,selection_radius_mm=1.6),
                    dict(name="corner",kind="line",zones=["side"],a_mm=[1,1,0],b_mm=[1,1,.728],
                         tolerance_mm=.001)]
            rod, edge = features.measure(surface,args)
            self.assertLess(rod["max_error_mm"],1e-10)
            self.assertAlmostEqual(rod["max_center_error_mm"],2**.5-1)
            self.assertAlmostEqual(edge["coverage_pct"],100)
            self.assertLess(edge["max_error_mm"],1e-10)
            args[1]["a_mm"] = [1,1,-.2]
            edge = features.measure(surface,args[1:])[0]
            self.assertAlmostEqual(edge["max_error_mm"],.2)
            self.assertAlmostEqual(edge["coverage_pct"],100*.728/.928)
            changed = dict(surface)
            changed["xyz"][0, 0] *= .5
            rod = features.measure(changed,args[:1])[0]
            self.assertLess(rod["signed_range_mm"][0],-.29)

    def test_mixed_data(self):
        import hashlib
        import preview
        path = self.folder/"surface.npz"
        (self.folder/"metadata.json").write_text(json.dumps({
            "payload_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()}}))
        preview.check_sources(self.folder)
        (self.folder/"cut_old.npz").write_bytes(b"foreign")
        with self.assertRaisesRegex(ValueError, "changed"):
            preview.check_sources(self.folder)

    def test_invalid_id(self):
        with h5py.File(self.h5, "r+") as f:
            f["meshes/1/faces/nodes/1/nodes"][0] = 2**32+1
        with self.assertRaisesRegex(ValueError, "ID out of range"):
            Mesh.load(self.h5)

    def test_report_source(self):
        (self.folder/"metadata.json").write_text(json.dumps(dict(sha256="a"*64,cells=3)))
        path = self.folder/"features.json"
        path.write_text(json.dumps(dict(sha256="b"*64)))
        with self.assertRaises(ValueError):
            report_html.render(self.folder)
        path.write_text(json.dumps(dict(sha256="a"*64,features=[dict(name="<script>",max_error_mm=0)])))
        self.assertIn("&lt;script&gt;",report_html.render(self.folder))

    def test_readbacks(self):
        meta = dict(faces=16,cells=3,sha256="a"*64,scale_to_m=.001,surface=self.surf)
        meshing = """> /report/quality-method ortho-quality
quality limits (min max ave) = (0.6 0.95 0.8)
> /report/cell-distribution * () quality 0 1 20
counts: (1 0 0 1 0 0 0 1 0 0 0 0 0 0 0 0 0 0 0 0)
> /mesh/check-mesh
minimum volume: 0.8.
Done.
Auto-Transcript Stop Time: 13:00"""
        solver = """> /mesh/check
x-coordinate: min (m) = -0.001, max (m) = 0.001
y-coordinate: min (m) = -0.001, max (m) = 0.001
z-coordinate: min (m) = 0.0, max (m) = 0.000728
minimum volume (m3): 8.0e-10
Done.
> /mesh/size-info
0 3 16 16 1
> /mesh/quality
Minimum Orthogonal Quality = 0.6
Maximum Aspect Ratio = 10
Auto-Transcript Stop Time: 13:05"""
        result = verify.parse(meshing,solver,meta,limit=3)
        self.assertEqual(result["failures"],[])
        self.assertIsNone(result["warp_max"])
        self.assertEqual(len(verify.parse(meshing,solver,meta,2,.7)["failures"]),2)
        for bad in (solver.replace("0 3 16 16 1","0 3 16 16 1\ntotal 4 25 20 2"),
                    solver.replace("0.000728","0.728"),solver.replace("Done.","Failed"),
                    solver.replace("0 3 16","0 4 16"),solver.replace("0.6","0.4")):
            with self.assertRaises(ValueError):
                verify.parse(meshing,bad,meta)

if __name__ == "__main__":
    unittest.main()
