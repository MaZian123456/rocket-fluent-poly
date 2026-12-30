"""Offline workflow and budget tests. No Fluent process or project files required."""
import contextlib
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
import plan


def example():
    return json.loads((ROOT/"assets"/"example.json").read_text(encoding="utf-8"))


class Task:
    def __init__(self, calls, name, actual):
        self.calls, self.name, self.actual = calls, name, actual
        self.Arguments = self
        self.args = {}

    def __call__(self):
        return dict(self.args, BLZoneList=self.actual)

    def State(self):
        return "Up-to-date"

    def setState(self, args):
        self.args = args

    def Execute(self):
        self.calls.append((self.name, self.args))

    def UpdateChildTasks(self, **kwargs):
        self.calls.append(("update", kwargs))

    def InsertNextTask(self, **kwargs):
        self.calls.append(("insert", kwargs))

    def AddChildToTask(self):
        self.calls.append(("child", self.args))

    def InsertCompoundChildTask(self):
        pass


class Workflow:
    def __init__(self, actual):
        self.calls = []
        self.tasks = {}
        self.actual = actual
        self.TaskObject = self

    def __getitem__(self, name):
        return self.tasks.setdefault(name, Task(self.calls, name, self.actual))

    def InitializeWorkflow(self, **kwargs):
        self.calls.append(("initialize", kwargs))


class TestPlan(unittest.TestCase):
    def test_stages_and_readback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            c = example()
            info = plan.generate(c, root)
            self.assertAlmostEqual(info["stack_mm"], .728)
            self.assertEqual(info["layer_heights_mm"], [.2, .24, .288])
            self.assertEqual(len(list(root.glob("*/run.jou"))), 6)
            flow = (root/"workflow.py").read_text(encoding="ascii")
            compile(flow, "workflow.py", "exec")
            jobs = plan.journals(c)
            self.assertIn("uniform_1", flow)
            self.assertIn("prepare()", jobs["30_poly"])
            self.assertIn("poly.msh.h5", jobs["30_poly"])
            for cmd in ("/report/cell-quality-limits", "/report/cell-distribution",
                        "/mesh/check-mesh", "/report/mesh-size"):
                self.assertIn(cmd, jobs["40_readback"])
            for cmd in ("/mesh/check", "/mesh/size-info", "/mesh/quality"):
                self.assertIn(cmd, jobs["50_solver"])
            for stage, text in jobs.items():
                self.assertTrue(text.endswith("/exit yes\n"))
                self.assertEqual((root/stage/"run.jou").read_text(), text)
            with self.assertRaisesRegex(ValueError, "empty output"):
                plan.generate(c, root)

    def test_checkpoint_and_no_inlets(self):
        c = example()
        c["source"]["file"] = "imported.msh.h5"
        c["boundaries"]["inlet_labels"] = []
        c["surface"]["face_sizes"].pop()
        plan.validate(c)
        job = plan.journals(c)["00_import"]
        self.assertIn("/file/read-mesh ../input/imported.msh.h5", job)
        self.assertNotIn("import_cad()", job)

    def test_overlaps_and_budget(self):
        c = example()
        for b in c["bois"]:
            b.update(start_mm=[0, 0, 0], length_mm=100, radius_mm=30)
        c["budget"]["cell_limit"] = 100
        plan.validate(c)
        info = plan.estimate(c)
        self.assertTrue(info["budget_warning"])
        raw = math.pi*30**2*100
        self.assertAlmostEqual(sum(info["effective_boi_mm3"].values()), raw)
        self.assertAlmostEqual(info["effective_boi_mm3"][c["bois"][0]["body_label"]], raw)

    def test_reject_bad_input(self):
        for change in [
            lambda c: c["layers"].update(first_mm=0),
            lambda c: c["layers"].update(count=2.5),
            lambda c: c["layers"].update(ratio=float("nan")),
            lambda c: c["boundaries"]["wall_zones"].append("plume-inlet"),
            lambda c: c["bois"][1].update(radius_mm=15500),
            lambda c: c["bois"][2].update(start_mm=[0, 80, 0]),
            lambda c: c["source"].update(file="../another.scdoc"),
            lambda c: c["source"].update(file="file\n/exit yes.scdoc"),
            lambda c: c["surface"]["curvature"][0].update(labels=["missing"]),
            lambda c: c["regions"].update(void="air-domain"),
        ]:
            c = example()
            change(c)
            with self.assertRaises(ValueError):
                plan.validate(c)

    def test_embedded_calls_and_wall_guard(self):
        c = example()
        for correct in (True, False):
            walls = list(c["boundaries"]["wall_zones"])
            if not correct:
                walls[0] = c["boundaries"]["inlet_labels"][0]
            workflow = Workflow(walls)
            ctx = dict(workflow=workflow)
            with patch("builtins.open", return_value=io.StringIO(json.dumps(c))):
                exec(plan.WORKFLOW, ctx)
            with contextlib.redirect_stdout(io.StringIO()), patch("os.path.isfile", return_value=True):
                for name in ("import_cad", "confirm_import", "surface", "regions"):
                    ctx[name]()
                if not correct:
                    with self.assertRaisesRegex(RuntimeError, "wall scope"):
                        ctx["prepare"]()
                    with self.assertRaisesRegex(RuntimeError, "scope checks"):
                        ctx["volume"]()
                    continue
                for name in ("prepare", "volume", "improve"):
                    ctx[name]()
            bois = [args for name, args in workflow.calls if name == "child"
                    and args.get("BOIExecution") == "Body Of Influence"]
            self.assertEqual([p["BOISize"] for p in bois], [2, 10, 50])
            bl = next(a for name, a in workflow.calls if name == "child" and "BLControlName" in a)
            self.assertEqual((bl["FirstHeight"], bl["NumberOfLayers"], bl["Rate"]), (.2, 3, 1.2))
            vol = dict(workflow.calls)["Generate the Volume Mesh"]
            self.assertEqual(vol["VolumeFill"], "polyhedra")
            self.assertEqual(vol["VolumeMeshPreferences"]["UseSizeField"], "yes")

    def test_stage_relative_paths_and_embedded_calls(self):
        c = example()
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            plan.generate(c, root)
            cad = root/"input"/c["source"]["file"]
            cad.touch()
            try:
                for stage in ("00_import", "10_surface", "20_regions", "30_poly"):
                    os.chdir(root/stage)
                    context = dict(workflow=Workflow(c["boundaries"]["wall_zones"]))
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        for line in Path("run.jou").read_text(encoding="ascii").splitlines():
                            if line.startswith("(%py-exec "):
                                exec(json.loads(line[len("(%py-exec "):-1]), context)
                    self.assertIn("PLAN_OK "+stage, output.getvalue())
                    if stage == "00_import":
                        cad.unlink()
                        with contextlib.redirect_stdout(output), self.assertRaisesRegex(RuntimeError, "unavailable"):
                            context["confirm_import"]()
            finally:
                os.chdir(previous)

    def test_optional_import_inspection(self):
        try:
            import h5py
            import numpy as np
        except ImportError:
            self.skipTest("Import inspection requires h5py and NumPy")
        c = example()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"test.msh.h5"
            with h5py.File(path, "w") as f:
                m = f.create_group("meshes/1")
                m.attrs["units"] = np.bytes_("mm")
                m.attrs["cellCount"] = [0]
                names = ";".join(b["face_zone"] for b in c["bois"])
                m["faces/zoneTopology/name"] = [names.encode()]
                m["faces/zoneTopology/minId"] = [1, 33, 65]
                m["faces/zoneTopology/maxId"] = [32, 64, 96]
                xyz = c["bounds_mm"].copy()
                triangles = []
                for b in c["bois"]:
                    first = len(xyz)+1
                    r, length = b["radius_mm"], b["length_mm"]
                    for x in (0, length):
                        for a in np.arange(8)*np.pi/4:
                            xyz.append(np.array(b["start_mm"])+[x, r*np.cos(a), r*np.sin(a)])
                    xyz.extend([b["start_mm"], np.array(b["start_mm"])+[length, 0, 0]])
                    for i in range(8):
                        j, k = first+i, first+(i+1)%8
                        triangles.extend([[j,k,k+8], [j,k+8,j+8], [first+16,k,j], [first+17,j+8,k+8]])
                m["nodes/coords/1"] = np.array(xyz, float)
                m["nodes/coords/1"].attrs["minId"] = [1]
                m["faces/nodes/1/nodes"] = np.array(triangles, dtype="u4").ravel()
                m["faces/nodes/1/nnodes"] = np.full(96, 3, dtype="i2")
                m["faces/nodes/1"].attrs["minId"] = [1]
            with contextlib.redirect_stdout(io.StringIO()):
                plan.inspect_import(c, path, .01)
                c["bois"][2]["radius_mm"] += 25
                with self.assertRaisesRegex(ValueError, "dimensions"):
                    plan.inspect_import(c, path, .01)


if __name__ == "__main__":
    unittest.main()
