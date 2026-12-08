"""Summaries on equal temporal support and matching engineering references."""
from collections import defaultdict
from datetime import date
from statistics import mean, median


def period_summaries(rows):
    groups = defaultdict(list)
    for row in rows:
        family = "hls" if "hls" in (row.get("collection") or "").lower() else "sentinel-2"
        groups[family, row["date"][:7]].append(row)
    months = []
    for (family, month), values in sorted(groups.items()):
        days = defaultdict(list)
        coverage = defaultdict(list)
        for row in values:
            if row.get("ndvi") is not None:
                days[row["date"]].append(row["ndvi"])
            if row.get("quality", {}).get("status") == "accepted" and row.get("fvc") is not None:
                coverage[row["date"]].append(row["fvc"])
        months.append({"product_family": family, "month": month,
                       "scene_ids": [r["scene_id"] for r in values],
                       "observed_days": len(days), "total_scenes": len(values),
                       "mean_ndvi": mean(median(v) for v in days.values()) if days else None,
                       "fvc_days": len(coverage),
                       "mean_fvc": mean(median(v) for v in coverage.values()) if coverage else None})
    seasons = []
    keys = sorted({(m["product_family"], m["month"][:4]) for m in months})
    for family, year in keys:
        window = [m for m in months if m["product_family"] == family and m["month"][:4] == year
                  and 5 <= int(m["month"][5:]) <= 9 and m["mean_ndvi"] is not None]
        fvc_window = [m for m in months if m["product_family"] == family and m["month"][:4] == year
                      and 5 <= int(m["month"][5:]) <= 9 and m["mean_fvc"] is not None]
        seasons.append({"year": int(year), "product_family": family, "expected_months": 5,
                        "mean_fvc": mean(m["mean_fvc"] for m in fvc_window) if fvc_window else None,
                        "fvc_months_present": [int(m["month"][5:]) for m in fvc_window],
                        "months_present": [int(m["month"][5:]) for m in window],
                        "mean_ndvi": mean(m["mean_ndvi"] for m in window) if window else None,
                        "partial": len(window) < 5})
    return {"monthly": months, "growing_seasons": seasons}


def seasonal_deviation(rows):
    accepted = [r for r in rows if r.get("quality", {}).get("status") == "accepted"
                and r.get("fvc") is not None]
    missing = {"status": "insufficient", "current_fvc": None, "reference_fvc": None,
               "delta_fvc_pp": None, "years": [], "scene_ids": []}
    if not accepted:
        return dict(missing, reason="暂无质量合格的覆盖度估算")
    last = max(accepted, key=lambda r: r["acquired_at"])
    current = date.fromisoformat(last["date"])
    family = last["provenance"]["source"]
    by_year = defaultdict(list)
    for r in accepted:
        day = date.fromisoformat(r["date"])
        if day.year >= current.year or r["provenance"]["source"] != family:
            continue
        if r.get("source_resolution_m") != last.get("source_resolution_m"):
            continue
        # A leap-year reference calendar also supports observations on February 29.
        if abs((current.replace(year=2000) - day.replace(year=2000)).days) <= 15:
            by_year[day.year].append(r)
    years = sorted(by_year)
    result = dict(missing, current_fvc=last["fvc"], scene_id=last["scene_id"], years=years,
                  scene_ids=[r["scene_id"] for y in years for r in by_year[y]])
    if len(years) < 2:
        return dict(result, reason="同一产品与分辨率下，历年同期前后 15 天的有效资料不足两个年度")
    baseline = median(median(r["fvc"] for r in by_year[y]) for y in years)
    return dict(result, status="matched", reference_fvc=baseline,
                delta_fvc_pp=(last["fvc"] - baseline) * 100,
                reason="逐年取同期前后 15 天覆盖度中位数，各年等权；各景有效范围可能略有差异")


def reference_match(plot, other, as_of):
    """Require registered vegetation, stage and comparable completed growth years."""
    if plot["id"] == other["id"] or plot.get("kind") != "restoration" or other.get("kind") != "restoration":
        return False
    kind = (plot.get("vegetation") or "").strip()
    if not kind or kind in ("待登记","未知","待确认") or kind != (other.get("vegetation") or "").strip():
        return False
    # Compare documented establishment dates. Archived assessments can still replay
    # their historical protocol, using two records collected under that protocol.
    if any("vegetation_stage" in p or "established_on" in p for p in (plot, other)):
        stage, onset = "vegetation_stage", "established_on"
    else:
        stage, onset = "stage", "start_date"
    if plot.get(stage) in (None, "unknown") or plot[stage] != other.get(stage):
        return False
    if not all(p.get(onset) for p in (plot, other)):
        return False
    day = date.fromisoformat(as_of)
    ages = [(day - date.fromisoformat(p[onset])).days for p in (plot, other)]
    return min(ages) >= 0 and abs(ages[0] - ages[1]) <= 365


def peer_comparison(rows, peers):
    eligible = [r for r in rows if r.get("ndvi") is not None and
                "hls" not in (r.get("collection") or "").lower()]
    if not eligible:
        return {"status":"insufficient","peers":[],"reason":"缺少质量合格的地块观测"}
    last = max(eligible, key=lambda r:r["acquired_at"])
    matched = []
    for plot, series in peers:
        same = next((r for r in series if r["scene_id"] == last["scene_id"] and r.get("ndvi") is not None), None)
        if same:
            matched.append({"plot_id": plot["id"], "name": plot["name"], "ndvi": same["ndvi"]})
    baseline = median(p["ndvi"] for p in matched) if matched else None
    return {"status":"matched" if matched else "insufficient", "peers":matched,
            "scene_id":last["scene_id"], "reference_ndvi":baseline,
            "delta_ndvi":last["ndvi"] - baseline if baseline is not None else None,
            "reason":"同一过境，植被类型、阶段和记录年限相近" if matched else
                     "暂无同一过境且植被类型、阶段与记录年限可比的监测地块"}
