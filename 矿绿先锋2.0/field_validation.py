"""独立地块覆盖度核验。输入已聚合到卫星像元支撑范围的参考覆盖度。"""
import argparse
import csv
import datetime as dt
import json
import math
from pathlib import Path
from statistics import mean

from green_workbench import parse_acquisition


def fit_and_verify(rows):
    train = [r for r in rows if r["split"] == "calibration"]
    test = [r for r in rows if r["split"] == "validation"]
    if {r["plot_id"] for r in train} & {r["plot_id"] for r in test}:
        raise ValueError("同一工程地块不得同时用于端点拟合和独立验证")
    if len(train) < 2 or not test:
        raise ValueError("需要至少两个不同覆盖度的校准样本和独立地块上的验证样本")
    x = [r["reference"] for r in train]
    y = [r["ndvi"] for r in train]
    mx, my = mean(x), mean(y)
    spread = sum((v - mx) ** 2 for v in x)
    if spread < 1e-8:
        raise ValueError("校准样本的覆盖度缺少变化")
    slope = sum((v - mx) * (n - my) for v, n in zip(x, y)) / spread
    soil = my - slope * mx
    vegetation = soil + slope
    if not -1 <= soil < vegetation <= 1 or slope < .05:
        raise ValueError("拟合端点无效，请核对样方和地表类别")
    for row in test:
        row["estimate"] = max(0., min(1., (row["ndvi"] - soil) / slope))
        row["error_pp"] = 100 * (row["estimate"] - row["reference"])
    errors = [r["error_pp"] for r in test]
    by_type = {}
    for kind in sorted({r["vegetation"] for r in test}):
        group = [r for r in test if r["vegetation"] == kind]
        by_type[kind] = {"n": len(group), "mae_pp": mean(abs(r["error_pp"]) for r in group),
                         "bias_pp": mean(r["error_pp"] for r in group)}
    return {"calibration": {"ndvi_soil": soil, "ndvi_vegetation": vegetation,
                            "source": "地块分组的参考覆盖度线性拟合", "version": "field-linear-v1"},
            "training_samples": len(train), "independent_samples": len(test),
            "reference_cover_span": [min(x), max(x)],
            "independent_plots": sorted({r["plot_id"] for r in test}),
            "mae_pp": mean(map(abs, errors)), "bias_pp": mean(errors),
            "rmse_pp": math.sqrt(mean(v*v for v in errors)), "by_vegetation": by_type,
            "matched_samples": rows}


def pixel_ndvi(grid, lon, lat):
    # Rows may be rotated in WGS84. Test the actual quadrilateral corners.
    for i, line in enumerate(grid["layers"]["ndvi"][0]):
        for j, value in enumerate(line):
            if value is None:
                continue
            corners = grid["corners"]
            ring = [corners[i][j], corners[i][j+1], corners[i+1][j+1], corners[i+1][j]]
            signs = [(b[0]-a[0])*(lat-a[1]) - (b[1]-a[1])*(lon-a[0])
                     for a,b in zip(ring, ring[1:] + ring[:1])]
            if max(signs) <= 0 or min(signs) >= 0:
                return value
    return None


def in_ring(lon, lat, ring):
    inside = False
    for (x1,y1),(x2,y2) in zip(ring,ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat-y1)*(x2-x1)/(y2-y1):
            inside = not inside
    return inside


def evaluate(app, path, max_days=3):
    seen, matched, skipped = set(), [], []
    grid_key, comparison = None, None
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        entries = list(csv.DictReader(source))
    for row in sorted(entries, key=lambda r: (r.get("plot_id",""), r.get("scene_id",""))):
        sample = row["survey_id"].strip()
        if not sample or sample in seen:
            raise ValueError("调查编号缺失或重复")
        seen.add(sample)
        if row["split"] not in ("calibration","validation"):
            raise ValueError("split 须为 calibration 或 validation")
        if row.get("support") != "pixel" or not row.get("evidence","").strip():
            skipped.append({"survey_id": sample, "reason": "缺少像元尺度参考或证据编号"})
            continue
        plot = app.plot(row["plot_id"])
        if int(row["boundary_version"]) != plot["version"]:
            raise ValueError("样方与当前地块边界版本不符：" + sample)
        key = (plot["id"], row["scene_id"])
        if key != grid_key:
            comparison = app.green.compare({"plot_id": key[0], "scene_ids": [key[1]]})
            grid_key = key
        source_time = parse_acquisition(comparison["selected_scenes"][0]["acquired_at"])
        observed = parse_acquisition(row["observed_at"])
        if abs(source_time - observed) > dt.timedelta(days=max_days):
            skipped.append({"survey_id": sample, "reason": "超过允许的配对时差"})
            continue
        lon, lat, reference = map(float, (row["longitude"], row["latitude"], row["green_cover_fraction"]))
        if not (-180 <= lon <= 180 and -90 <= lat <= 90 and 0 <= reference <= 1):
            raise ValueError("坐标或覆盖度异常：" + sample)
        planned = in_ring(lon,lat,plot["geometry"]["coordinates"][0]) and not any(
            in_ring(lon,lat,area["coordinates"][0]) for area in plot.get("exclusions",[]))
        value = pixel_ndvi(comparison["map"], lon, lat) if planned else None
        if value is None:
            skipped.append({"survey_id": sample, "reason": "无对应有效像元"})
            continue
        matched.append({"survey_id": sample, "plot_id": plot["id"], "split": row["split"],
                        "scene_id": row["scene_id"], "reference": reference, "ndvi": value,
                        "vegetation": plot.get("vegetation") or "待登记", "evidence": row["evidence"]})
    result = fit_and_verify(matched)
    result["skipped_samples"] = skipped
    return result


if __name__ == "__main__":
    from server import App
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", help="已匹配影像场景、像元和独立地块分组的 CSV")
    parser.add_argument("--state")
    parser.add_argument("--max-days", type=int, default=3)
    args = parser.parse_args()
    if args.max_days < 0:
        parser.error("配对时差须为非负值")
    try:
        print(json.dumps(evaluate(App(state=args.state), args.samples, args.max_days),
                         ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, KeyError) as error:
        parser.exit(2, "核验尚未完成：" + str(error) + "\n")
