"""Optional, locally verified measurements for the standalone HTML viewer."""
import json
import html
import math


def render(data):
    meta = data/"metadata.json"
    if not meta.exists():
        if any((data/f).exists() for f in ("quality.json", "features.json")):
            raise ValueError("Measurement files require metadata.json")
        return ""
    m = json.loads(meta.read_text(encoding="utf-8"))
    rows = []
    if "cells" in m:
        rows.append(("体单元", f"{m['cells']:,}"))
    if "layers" in m:
        layers = m["layers"]["all"]
        for i, (p, h) in enumerate(zip(layers["coverage_pct"], layers["weighted_p05_p50_p95_mm"]), 1):
            height = f"中位厚度 {h[1]:.5g} mm" if h else "无可追踪样本"
            rows.append((f"第 {i} 层", f"可追踪面积 {p:.2f}%　{height}"))
    notes = []
    for f in ("quality.json", "features.json"):
        path = data/f
        if not path.exists():
            continue
        obj = json.loads(path.read_text(encoding="utf-8"))
        if not obj.get("sha256") or obj["sha256"] != m.get("sha256"):
            raise ValueError(f"{f} references a different mesh")
        if f == "quality.json":
            rows.extend([
                ("正交质量", f"最低 {obj['min_oq']:.5g}　平均 {obj['avg_oq']:.5g}"),
                ("最小体积", f"{obj['min_volume_m3']:.5g} m³"),
                ("最大长宽比", f"{obj['max_aspect']:.5g}"),
            ])
            if obj.get("warp_max") is not None:
                rows.append(("面翘曲指标", f"最大 {obj['warp_max']:.5g}　≥ 0.5 共 {obj['warp_ge_05']:,} 个"))
            notes.extend(obj["notes"])
            notes.extend("未满足要求 · "+s for s in obj["failures"])
        else:
            for item in obj["features"]:
                value = float(item["max_error_mm"])
                if not math.isfinite(value):
                    raise ValueError("Nonfinite geometry result")
                detail = f"最大偏差 {value:.6g} mm"
                if "coverage_pct" in item:
                    detail += f"　锐边覆盖 {item['coverage_pct']:.4f}%"
                if "max_center_error_mm" in item:
                    detail += f"　面顶点均值的最大径向偏差 {item['max_center_error_mm']:.6g} mm"
                rows.append((item["name"], detail))
    if not rows and not notes:
        return ""
    text = "".join('<div style="padding:4px 0"><b>'+html.escape(k)+'</b>　'+html.escape(v)+'</div>'
                   for k, v in rows)
    text += "".join('<p style="color:#904821">'+html.escape(n)+'</p>' for n in notes)
    return ('<details style="max-height:32vh;overflow:auto;flex:none;padding:8px 18px;background:white;border-top:1px solid #dbe4ec">'
            '<summary style="cursor:pointer;font-weight:600">网格检查结果</summary>'+text+'</details>')
