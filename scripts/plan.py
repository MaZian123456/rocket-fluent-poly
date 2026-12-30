"""Generate Fluent 2022 R1 journals or inspect a faceted import. Never starts Fluent."""
import argparse
import json
import math
from pathlib import Path
import re


def require(condition, message):
    if not condition:
        raise ValueError(message)


def value(x, name, low=0, high=math.inf, integer=False):
    require(type(x) in (int, float) and math.isfinite(x) and low < x < high
            and (not integer or type(x) is int), f"Invalid {name}: {x!r}")


def vector(x):
    require(isinstance(x, list) and len(x) == 3, "Expected an XYZ array in mm")
    for n in x:
        value(n, "coordinate", -math.inf)


def labels(names, empty=False):
    require(isinstance(names, list) and (empty or names), "Expected an array of labels")
    for name in names:
        require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_.:-]*", name),
                f"Use lowercase Fluent identifiers without spaces: {name!r}")
    require(len(set(names)) == len(names), f"Duplicate label or zone: {names}")


def validate(c):
    require(c["fluent_release"] == "2022 R1", "Only the 2022 R1 task schema is supported")
    src = c["source"]
    require(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.(scdoc|msh\.h5)", src["file"]),
            "Use a simple .scdoc or .msh.h5 filename inside the generated input/ directory")
    value(src["feature_angle_deg"], "CAD feature angle", 0, 180)
    lo, hi = c["bounds_mm"]
    vector(lo)
    vector(hi)
    require(all(a < b for a, b in zip(lo, hi)), "Invalid farfield bounds")
    b = c["boundaries"]
    far, jets, walls = (b[k] for k in ("farfield_labels", "inlet_labels", "wall_labels"))
    labels(far)
    require(len(far) == 6, "The box requires six farfield face labels")
    labels(jets, empty=True)
    labels(walls)
    labels(b["wall_zones"] + far + jets)
    labels(b["wall_zones"])
    require(b["old_inlet_type"] in ("wall", "velocity-inlet"), "Unexpected original inlet type")
    labels([c["regions"]["exterior"], c["regions"]["void"]])
    controls = c["bois"]
    require(len(controls) == 3, "Supply three independent cylindrical BOI bodies")
    labels(far + jets + walls + [a["body_label"] for a in controls])
    labels(far + jets + walls + [a["face_zone"] for a in controls])
    for a in controls:
        vector(a["start_mm"])
        for key in ("length_mm", "radius_mm", "size_mm"):
            value(a[key], key)
        x, y, z = a["start_mm"]
        r = a["radius_mm"]
        require([y, z] == controls[0]["start_mm"][1:], "Only coaxial +X cylinders are supported")
        require(lo[0] < x < x+a["length_mm"] < hi[0] and
                lo[1] < y-r < y+r < hi[1] and lo[2] < z-r < z+r < hi[2],
                f"BOI reaches or crosses the farfield: {a['body_label']}")
    s, p, layer, budget = (c[k] for k in ("surface", "poly", "layers", "budget"))
    for item in (s, p):
        value(item["growth"], "growth", 1)
        value(item["max_mm"], "maximum size")
    for a in controls:
        value(a["size_mm"], "BOI size", 0, min(s["max_mm"], p["max_mm"]))
    value(s["cells_per_gap"], "cells per gap")
    value(s["min_mm"], "surface minimum", 0, s["max_mm"])
    value(s["angle_deg"], "surface angle", 0, 180)
    for group in ("face_sizes", "curvature"):
        known = set()
        for a in s[group]:
            labels(a["labels"])
            selected = set(a["labels"])
            require(selected <= set(walls+jets) and not selected & known,
                    f"Unknown or multiply scoped {group} label: {a['labels']}")
            known.update(selected)
            if group == "face_sizes":
                value(a["size_mm"], "face size", 0, s["max_mm"])
            else:
                value(a["angle_deg"], "local angle", 0, 180)
                value(a["max_mm"], "local maximum", 0, s["max_mm"])
                value(a["min_mm"], "local minimum", 0, a["max_mm"])
    improve = s["improve"]
    value(improve["angle_deg"], "improvement angle", 0, 180)
    value(improve["min_mm"], "improvement minimum", 0, s["max_mm"])
    value(p["feature_angle_deg"], "poly feature angle", 0, 180)
    for item, fields in [(improve, ("initial_limit", "target", "collapse")),
                         (p, ("merge_skew", "warning_oq", "improve_target"))]:
        for key in fields:
            value(item[key], key, 0, 1)
        value(item["steps"], "iterations", integer=True)
    value(layer["first_mm"], "first height")
    value(layer["count"], "layer count", 0, 101, integer=True)
    value(layer["ratio"], "layer ratio")
    require(layer["ratio"] >= 1, "Layer ratio must be at least one")
    value(layer["max_aspect"], "maximum prism aspect")
    value(layer["min_aspect"], "minimum prism aspect", 0, layer["max_aspect"])
    value(layer["gap_factor"], "gap factor", 0, 1)
    for key in ("cell_limit", "wall_face_estimate"):
        value(budget[key], key, integer=True)
    for key in ("core_multiplier", "reserve_factor"):
        value(budget[key], key)
    require(budget["reserve_factor"] >= 1, "Reserve factor must be at least one")


def estimate(c):
    """Split the cylinder union into axial slabs and annuli, finest size wins."""
    controls = c["bois"]
    domain = math.prod(b-a for a, b in zip(*c["bounds_mm"]))
    cuts = sorted({b["start_mm"][0]+dx for b in controls for dx in (0, b["length_mm"])})
    volumes = {b["body_label"]: 0.0 for b in controls}
    for x0, x1 in zip(cuts, cuts[1:]):
        active = [b for b in controls if b["start_mm"][0] <= x0 and
                  b["start_mm"][0]+b["length_mm"] >= x1]
        previous = 0.0
        for r in sorted({b["radius_mm"] for b in active}):
            finest = min((b for b in active if b["radius_mm"] >= r), key=lambda b: b["size_mm"])
            volumes[finest["body_label"]] += math.pi*(r*r-previous*previous)*(x1-x0)
            previous = r
    core = (domain-sum(volumes.values())) / c["poly"]["max_mm"]**3
    core += sum(volumes[b["body_label"]] / b["size_mm"]**3 for b in controls)
    budget, layer = c["budget"], c["layers"]
    heights = [layer["first_mm"]*layer["ratio"]**i for i in range(layer["count"])]
    bl = budget["wall_face_estimate"]*len(heights)
    estimate_cells = math.ceil((core*budget["core_multiplier"]+bl)*budget["reserve_factor"])
    return dict(layer_heights_mm=heights, stack_mm=sum(heights), effective_boi_mm3=volumes,
                core_proxy=core, prism_proxy=bl, screening_cells=estimate_cells,
                cell_limit=budget["cell_limit"], budget_warning=estimate_cells >= budget["cell_limit"])


# This source runs in Fluent's embedded interpreter, not the planning process.
WORKFLOW = '''import json
import os
with open("../settings.json") as stream:
    cfg = json.load(stream)

def require_task(name):
    task = workflow.TaskObject[name]
    if task.State() != "Up-to-date":
        raise RuntimeError("Workflow checkpoint missing or stale: "+name+" "+str(task()))
    return task

def go(name, args=None, update_children=False):
    task = workflow.TaskObject[name]
    if args is not None:
        task.Arguments.setState(args)
    if update_children:
        task.UpdateChildTasks(SetupTypeChanged=True)
    print("EXECUTING", name, task.Arguments())
    task.Execute()
    print("TASK", name, task())
    return require_task(name)

def child(parent, name, args):
    task = workflow.TaskObject[parent]
    task.Arguments.setState(args)
    task.AddChildToTask()
    task.InsertCompoundChildTask()
    return go(name)

def import_cad():
    source = cfg["source"]
    workflow.InitializeWorkflow(WorkflowType="Watertight Geometry")
    path = os.path.abspath("../input/"+source["file"]).replace(os.sep, "/")
    go("Import Geometry", dict(FileName=path, LengthUnit="mm",
       CadImportOptions=dict(FeatureAngle=source["feature_angle_deg"], ImportNamedSelections=True)))

def confirm_import():
    task = require_task("Import Geometry")
    print("IMPORT", task())
    source = task.Arguments().get("FileName")
    if source and not os.path.isfile(source):
        raise RuntimeError("The checkpoint references an unavailable CAD file: "+str(source))
    print("PLAN_OK 00_import")

def surface():
    require_task("Import Geometry")
    s = cfg["surface"]
    for key, prefix, kind in (("bois","boi_","Body Of Influence"),
                              ("face_sizes","facesize_","Face Size"),
                              ("curvature","curvature_","Curvature")):
        items = cfg[key] if key=="bois" else s[key]
        for index, entry in enumerate(items, 1):
            name = prefix+str(index)
            labels = [entry["body_label"]] if key=="bois" else entry["labels"]
            args = dict(AddChild="yes", BOIControlName=name, BOIExecution=kind,
                        BOIZoneorLabel="label", BOIFaceLabelList=labels, BOIGrowthRate=s["growth"])
            if key=="curvature":
                args.update(BOIMinSize=entry["min_mm"], BOIMaxSize=entry["max_mm"],
                            BOICurvatureNormalAngle=entry["angle_deg"])
            else:
                args["BOISize"] = entry["size_mm"]
            child("Add Local Sizing", name, args)
    go("Generate the Surface Mesh", dict(
       CFDSurfaceMeshControls=dict(MinSize=s["min_mm"], MaxSize=s["max_mm"],
           GrowthRate=s["growth"], SizeFunctions="Curvature & Proximity",
           CurvatureNormalAngle=s["angle_deg"], CellsPerGap=s["cells_per_gap"],
           ScopeProximityTo="edges"),
       SurfaceMeshPreferences=dict(ShowSurfaceMeshPreferences=True, SelfIntersectCheck="yes",
           SMQualityImprove="yes", SMQualityImproveLimit=s["improve"]["initial_limit"])))
    print("PLAN_OK 10_surface")

def regions():
    s = cfg["surface"]["improve"]
    require_task("Generate the Surface Mesh").InsertNextTask(CommandName="SurfaceMeshImprove")
    go("Improve Surface Mesh", dict(FaceQualityLimit=s["target"], SQMinSize=s["min_mm"],
       SMImprovePreferences=dict(ShowSMImprovePreferences=True, SIQualityMaxAngle=s["angle_deg"],
           SIQualityIterations=s["steps"], SIQualityCollapseLimit=s["collapse"], SIRemoveStep="no")))
    go("Describe Geometry", dict(
       SetupType="The geometry consists of both fluid and solid regions and/or voids",
       CappingRequired="No", WallToInternal="No"), True)
    b = cfg["boundaries"]
    f, j = b["farfield_labels"], b["inlet_labels"]
    go("Update Boundaries", dict(SelectionType="label", BoundaryLabelList=f+j,
       BoundaryLabelTypeList=["pressure-far-field"]*len(f)+["pressure-inlet"]*len(j),
       OldBoundaryLabelList=f+j, OldBoundaryLabelTypeList=["wall"]*len(f)+[b["old_inlet_type"]]*len(j)))
    go("Create Regions")
    print("PLAN_OK 20_regions")

prepared = False
def prepare():
    global prepared
    require_task("Create Regions")
    r, layer = cfg["regions"], cfg["layers"]
    go("Update Regions", dict(RegionNameList=["exterior-fluid","excluded-void"],
       RegionTypeList=["fluid","dead"], OldRegionNameList=[r["exterior"],r["void"]],
       OldRegionTypeList=["fluid","fluid"]))
    prism = child("Add Boundary Layers", "uniform_1", dict(AddChild="yes",
       OffsetMethodType="uniform", FirstHeight=layer["first_mm"], NumberOfLayers=layer["count"],
       Rate=layer["ratio"], BLControlName="uniform_1",
       FaceScope=dict(GrowOn="only-walls",RegionsType="fluid-regions"),
       LocalPrismPreferences=dict(ShowLocalPrismPreferences=True,IgnoreBoundaryLayers="no")))
    actual = sorted(prism.Arguments()["BLZoneList"])
    expected = sorted(cfg["boundaries"]["wall_zones"])
    if actual != expected:
        raise RuntimeError("Unexpected prism wall scope: "+str(actual)+" expected "+str(expected))
    print("PRISM_WALLS", actual)
    prepared = True

def volume():
    if not prepared:
        raise RuntimeError("Region and prism scope checks required")
    p, layer = cfg["poly"], cfg["layers"]
    go("Generate the Volume Mesh", dict(VolumeFill="polyhedra", MeshSolidRegions=False,
       MeshDeadRegions=False, ParallelMeshing=True,
       VolumeFillControls=dict(GrowthRate=p["growth"],TetPolyMaxCellLength=p["max_mm"]),
       PrismPreferences=dict(ShowPrismPreferences=True, PrismKeepFirstLayer="yes",
           PrismMinAspectRatio=layer["min_aspect"], PrismGapFactor=layer["gap_factor"],
           PrismMaxAspectRatio=layer["max_aspect"], IgnoreInflation="no"),
       VolumeMeshPreferences=dict(ShowVolumeMeshPreferences=True, UseSizeField="yes",
           QualityWarningLimit=p["warning_oq"], PolyFeatureAngle=p["feature_angle_deg"])))

def improve():
    p = cfg["poly"]
    require_task("Generate the Volume Mesh").InsertNextTask(CommandName="VolumeMeshImprove")
    go("Improve Volume Mesh", dict(CellQualityLimit=p["improve_target"],
       VMImprovePreferences=dict(ShowVMImprovePreferences=True, VIQualityIterations=p["steps"],
                                 VIgnoreFeature="no")))
    print("PLAN_OK 30_poly")
'''

REPORT = """/report/quality-method ortho-quality
/report/cell-quality-limits * ()
/report/cell-distribution * () quality 0 1 20
/mesh/check-mesh
/boundary/manage/list
/report/mesh-size"""


def journals(c):
    def invoke(call):
        return '(%py-exec "with open(\'../workflow.py\') as src: exec(src.read());'+call+'")'

    source = c["source"]["file"]
    start = (["/file/read-mesh ../input/"+source, invoke("confirm_import()")]
             if source.endswith(".msh.h5") else [invoke("import_cad();confirm_import()")])
    listing = ["/boundary/manage/list", "/objects/list"]
    stages = {
        "00_import": start+listing+["/file/write-mesh cad.msh.h5"],
        "10_surface": ["/file/read-mesh ../00_import/cad.msh.h5", invoke("surface()")]
                      +listing+["/file/write-mesh surface.msh.h5"],
        "20_regions": ["/file/read-mesh ../10_surface/surface.msh.h5", invoke("regions()")]
                      +listing+["/file/write-mesh regions.msh.h5"],
        "30_poly": ["/file/read-mesh ../20_regions/regions.msh.h5", invoke("prepare()"),
                    "/objects/list", "/mesh/scoped-prisms/list",
                    "/mesh/poly/controls/merge-skew "+str(c["poly"]["merge_skew"]),
                    "/mesh/poly/controls/smooth-controls/smooth-boundary no",
                    "/mesh/poly/controls/smooth-controls/smooth-on-layer yes",
                    '(%py-exec "volume()")', "/report/quality-method ortho-quality",
                    "/report/cell-quality-limits * ()", '(%py-exec "improve()")',
                    REPORT, "/file/write-mesh poly.msh.h5"],
        "40_readback": ["/file/read-mesh ../30_poly/poly.msh.h5", REPORT],
        "50_solver": ["/file/read-case ../30_poly/poly.msh.h5", "/mesh/check-verbosity 2",
                      "/mesh/check", "/mesh/size-info", "/mesh/quality",
                      "/define/boundary-conditions/list-zones"],
    }
    return {stage: "\n".join(lines+["/exit yes", ""]) for stage, lines in stages.items()}


def generate(c, root):
    validate(c)
    summary = estimate(c)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    require(not any(root.iterdir()), "Use an empty output directory to preserve checkpoints")
    (root/"input").mkdir()
    for name, data in [("settings.json", c), ("budget.json", summary)]:
        (root/name).write_text(json.dumps(data, indent=2, allow_nan=False)+"\n", encoding="ascii")
    (root/"workflow.py").write_text(WORKFLOW, encoding="ascii")
    for stage, text in journals(c).items():
        (root/stage).mkdir()
        (root/stage/"run.jou").write_text(text, encoding="ascii")
    return summary


def inspect_import(c, path, tolerance):
    """Optional check of imported geometry in mm. No edits or volume data."""
    import h5py
    import numpy as np
    value(tolerance, "geometry tolerance")
    with h5py.File(path, "r") as f:
        mesh = f["meshes/1"]
        require(np.asarray(mesh.attrs["units"]).item() in (b"mm", "mm"), "Expected imported mm")
        require(int(np.asarray(mesh.attrs["cellCount"]).item()) == 0, "Expected pre-surface import")
        coords = mesh["nodes/coords"]
        ranges = [(int(np.asarray(d.attrs["minId"]).item()), d) for d in coords.values()]
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for _, d in ranges:
            for i in range(0, len(d), 100000):
                q = d[i:i+100000]
                lo = np.minimum(lo, q.min(axis=0))
                hi = np.maximum(hi, q.max(axis=0))
        require(np.allclose([lo, hi], c["bounds_mm"], atol=tolerance, rtol=0),
                f"Unexpected imported bounds in mm: {lo} .. {hi}")
        topo = mesh["faces/zoneTopology"]
        names = topo["name"][0].decode().split(";")
        print("Imported face zones:", names)
        for b in c["bois"]:
            name = b["face_zone"]
            require(names.count(name) == 1, "Expected exactly one BOI surface zone: "+name)
            j = names.index(name)
            start, end = (int(topo[key][j]) for key in ("minId", "maxId"))
            sections = []
            for g in mesh["faces/nodes"].values():
                first = int(np.asarray(g.attrs["minId"]).item())
                a, z = max(0, start-first), min(len(g["nnodes"]), end-first+1)
                if z <= a:
                    continue
                num = g["nnodes"][:z]
                require(np.all(num[a:] == 3), "Expected triangular CAD facets on "+name)
                sections.append(g["nodes"][int(num[:a].sum()):int(num.sum())].reshape(-1, 3))
            require(sum(map(len, sections)) == end-start+1, "Missing BOI facets: "+name)
            ids, inv = np.unique(np.concatenate(sections).ravel(), return_inverse=True)
            tri = inv.reshape(-1, 3)
            pts = np.full((len(ids), 3), np.nan)
            for first, d in ranges:
                a, z = np.searchsorted(ids, [first, first+len(d)])
                if z > a:
                    pts[a:z] = d[int(ids[a])-first:int(ids[z-1])-first+1][ids[a:z]-ids[a]]
            require(np.isfinite(pts).all(), "Missing BOI vertices: "+name)
            edges = tri[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
            forward = np.sort(edges[:, 0]*len(pts)+edges[:, 1])
            reverse = np.sort(edges[:, 1]*len(pts)+edges[:, 0])
            require(np.array_equal(forward, reverse) and np.all(np.diff(forward) > 0)
                    and len(pts)*2 == len(tri)+4, "Check BOI shell topology: "+name)
            dx, dy, dz = (pts-b["start_mm"]).T
            r = np.hypot(dy, dz)
            length, radius = b["length_mm"], b["radius_mm"]
            require(abs(dx.min()) <= tolerance and abs(dx.max()-length) <= tolerance
                    and abs(r.max()-radius) <= tolerance, "Unexpected BOI dimensions: "+name)
            side = (dx > tolerance) & (dx < length-tolerance)
            require(np.all(abs(r[side]-radius) <= tolerance), "Non-cylindrical BOI wall: "+name)
            for station in (0, length):
                rim = (abs(dx-station) <= tolerance) & (abs(r-radius) <= tolerance)
                angles = np.sort(np.arctan2(dz[rim], dy[rim]))
                require(len(angles) >= 6 and np.diff(np.r_[angles, angles[0]+2*np.pi]).max() < np.pi/2,
                        "Incomplete circle on BOI end cap: "+name)
            print(name, "length/radius mm", dx.max()-dx.min(), r.max(), "facets", len(tri))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path)
    action.add_argument("--inspect", type=Path, help="check a 00_import/cad.msh.h5 checkpoint")
    parser.add_argument("--tolerance-mm", default=0.05, type=float)
    args = parser.parse_args()
    try:
        c = json.loads(args.config.read_text(encoding="utf-8-sig"))
        validate(c)
        if args.inspect:
            inspect_import(c, args.inspect, args.tolerance_mm)
        else:
            print(json.dumps(generate(c, args.out), indent=2))
    except (OSError, ValueError, TypeError, KeyError, ImportError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
