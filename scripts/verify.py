"""Reconcile fresh English Fluent 2022 R1 meshing and solver transcripts."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re

NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def number(text, field):
    hits = re.findall(field+r"\s*("+NUM+")", text)
    require(len(hits) == 1, "Expected one value for "+field)
    x = float(hits[0])
    require(math.isfinite(x), "Invalid "+field)
    return x


def transcript(p, mesh, command):
    if p.is_dir():
        choices = list(p.glob("*.trn"))
        require(len(choices) == 1, "Supply exactly one .trn per stage or give the exact transcript path")
        p = choices[0]
    text = p.read_text(encoding="utf-8", errors="replace")
    reads = re.findall(r"(?m)^\s*>\s*/file/(read-mesh|read-case)\s+([^\r\n]+)", text)
    require(len(reads) == 1 and reads[0][0] == command, "Use two independent single-file sessions")
    paths = [reads[0][1]]
    require(len(paths) == 1, f"Expected one {command} in {p.name}")
    src = (p.parent/paths[0].strip().strip('"').replace("\\", "/")).resolve()
    require(src.is_file() and src.samefile(mesh), f"Different mesh read by {p.name}")
    require(p.stat().st_mtime_ns >= mesh.stat().st_mtime_ns, "Transcript predates mesh")
    return text


def parse(meshing, solver, meta, limit=None, floor=None):
    for text, cmd in [(meshing, "check-mesh"), (solver, "check")]:
        block = re.split(r"(?m)^\s*>\s*/mesh/"+cmd+r"[ \t]*\r?$", text)
        require(len(block) == 2 and re.search(r"(?m)^\s*Done\.\s*$", block[1].split("\n>")[0]),
                "Missing or incomplete /mesh/"+cmd)
        require("Auto-Transcript Stop Time:" in block[1], "Incomplete Fluent session")
        require(not re.search(r"(?im)^\s*(?:Error[: ]|FATAL|Error Object|Traceback|FAILED\b|\*+\s*ERROR)", text),
                "Fluent reports an error. Inspect transcript.")
    require("/report/quality-method ortho-quality" in meshing, "Expected Orthogonal Quality")
    require(re.search(r"/report/cell-distribution\s+[*]\s+\(\)\s+quality\s+0\s+1\s+20", meshing),
            "Expected 20 bins between 0 and 1")
    stats = re.findall(r"quality limits \(min max ave\) = \(([^)]+)\)", meshing)
    counts = re.findall(r"(?m)^\s*counts:\s*\(([^)]+)\)", meshing)
    require(len(stats) == len(counts) == 1, "Use a separate, single readback")
    lo, hi, mean = map(float, stats[0].split())
    bins = list(map(int, counts[0].split()))[::-1]
    require(0 <= lo <= mean <= hi <= 1 and len(bins) == 20 and min(bins) >= 0
            and sum(bins) == meta["cells"], "Mesher distribution mismatch")
    require("/mesh/size-info" in solver and "/mesh/quality" in solver, "Missing solver reports")
    table = solver.split("/mesh/size-info",1)[1].split("\n>",1)[0]
    sizes = re.findall(r"(?im)^[ \t]*(\d+|total)[ \t]+(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]*$", table)
    total = [row for row in sizes if row[0].lower() == "total"]
    if not total and len(sizes) == 1 and sizes[0][0] == "0":
        total = sizes
    require(len(total) == 1, "Ambiguous solver totals")
    nc, nf, nv, nparts = map(int, total[0][1:])
    require((nc, nf) == (meta["cells"], meta["faces"]) and nv > 0 and nparts > 0,
            "Solver cell/face counts do not match the H5")
    so = number(solver, "Minimum Orthogonal Quality =")
    require(math.isclose(so, lo, rel_tol=2e-5, abs_tol=2e-6), "OQ differs across readbacks")
    ar = number(solver, "Maximum Aspect Ratio =")
    small = number(solver, r"minimum volume \(m3\):")
    other = number(meshing, r"minimum volume:") * meta["scale_to_m"]**3
    require(math.isclose(small, other, rel_tol=2e-5), "Volume or scale mismatch")
    for j, axis in enumerate("xyz"):
        line = re.findall(axis+r"-coordinate:\s*min \(m\) =\s*("+NUM+r"),\s*max \(m\) =\s*("+NUM+")", solver)
        require(len(line) == 1, "Missing solver extents")
        bounds = [meta["surface"][k][j] for k in ("min_m", "max_m")]
        require(all(math.isclose(float(x), y, rel_tol=2e-6, abs_tol=1e-10) for x, y in zip(line[0],bounds)),
                "Check coordinate scale for "+axis)
    failures, notes = [], []
    if small <= 0:
        failures.append("存在非正体积单元")
    if limit is not None and meta["cells"] > limit:
        failures.append(f"体单元数超过 {limit:,}")
    if floor is not None and min(so, lo) < floor:
        failures.append(f"最低正交质量小于 {floor:g}")
    if "Pressure far-field boundary condition can only be used with ideal gas law" in solver:
        notes.append("当前压力远场需配合理想气体密度模型，求解前核对工况。")
    dpm = re.findall(r"(\d+) degenerate subtets were found", solver)
    if dpm:
        notes.append(f"粒子跟踪内部剖分发现 {int(dpm[-1]):,} 个退化子四面体，使用 DPM 或迹线前复核。")
    warp = re.findall(r"Warp study over 0\.5 (\d+) quads \d+ max ("+NUM+")", solver)
    warnings = re.findall(r"(\d+) faces have warp greater than or equal to 0\.5", meshing)
    high = int(warp[-1][0]) if warp else int(warnings[-1]) if warnings else None
    if high or (warnings and int(warnings[-1])):
        notes.append("存在翘曲指标至少 0.5 的面，请定位并核对两次检查。")
    if not warp:
        notes.append("缺少求解器逐面翘曲统计，不能据此推断最大值。")
    if re.search(r"(?im)^\s*(?:warning\b|note:|.*\bfailed\b)", meshing+"\n"+solver):
        notes.append("日志有提示或警告。发布前逐条核对原始记录。")
    return dict(sha256=meta["sha256"], cells=meta["cells"], faces=meta["faces"],
                solver_nodes=nv, min_oq=lo, solver_min_oq=so, avg_oq=mean, max_oq=hi,
                histogram_ascending=bins, min_volume_m3=small, max_aspect=ar,
                warp_ge_05=high, warp_max=float(warp[-1][1]) if warp else None,
                dpm_degenerate_subtets=int(dpm[-1]) if dpm else None,
                failures=failures, notes=notes)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ["mesh", "data", "meshing", "solver"]:
        ap.add_argument(name, type=Path)
    ap.add_argument("--limit", type=int, help="Maximum permitted number of cells (inclusive)")
    ap.add_argument("--min-oq", type=float)
    args = ap.parse_args()
    require(args.limit is None or args.limit > 0, "Require a positive limit")
    require(args.min_oq is None or 0 <= args.min_oq <= 1, "Invalid lower bound")
    meta = json.loads((args.data/"metadata.json").read_text(encoding="utf-8"))
    with args.mesh.open("rb") as src:
        require(hashlib.file_digest(src, "sha256").hexdigest() == meta["sha256"], "Different H5 file")
    qa = parse(transcript(args.meshing, args.mesh, "read-mesh"),
               transcript(args.solver, args.mesh, "read-case"), meta, args.limit, args.min_oq)
    txt = json.dumps(qa, ensure_ascii=False, indent=2, allow_nan=False)
    with (args.data/"quality.json").open("x", encoding="utf-8") as dest:
        dest.write(txt+"\n")
    print(txt)
    if qa["failures"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
