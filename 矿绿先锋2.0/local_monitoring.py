"""Read the local sample series separately from the engineering area totals."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json


@lru_cache(maxsize=2)
def _load(path, boundary, ledger, mtimes):
    data = json.loads(path.read_text(encoding="utf8"))
    if (data["zones_sha256"] != sha256(boundary.read_bytes()).hexdigest()
            or data["ledger_sha256"] != sha256(ledger.read_bytes()).hexdigest()):
        return None
    return data


def catalogue(root):
    files = [Path(root)/p for p in ("data/coverage/local_samples.json",
             "data/xilutian21/design_zones.geojson", "data/coverage/passes.json")]
    if not all(path.is_file() for path in files):
        return None
    return _load(*files, tuple(path.stat().st_mtime_ns for path in files))


def usable_periods(zone):
    valid = [p for p in zone["periods"] if p["usable"]]
    # Recent October is the common comparison for all three footprints.
    return sorted(valid, key=lambda p: p["id"] != "local-october-2025-2026")


def days(row, key):
    return sorted({pair[key] for pair in row["pairs"]})


def context(zone):
    if zone["label"] == "沿线样带":
        return "道路狭窄，内缩 30 米后无连续核心。沿施工图道路轮廓选取整格落在图内的 10 米像元，反映道路沿线地表变化。"
    ratio = zone["ratio"]
    prefix = f"内缩 30 米后保留图示面积的 {ratio:.2f}%，低于整区评估的 15% 要求。"
    if zone["offset_m"] > 30:
        return prefix + f"环评表 2-1 与西端帮保护保育区共用中心坐标，该点距运修厂图示边界 {zone['offset_m']:.2f} 米。取附图 5 运修厂轮廓内距边至少 30 米的像元中心。"
    return prefix + "取施工图范围内距边至少 30 米的像元中心。"


def interpretation(row):
    low, high = row["shift_min_pp"], row["shift_max_pp"]
    if low <= 0 <= high:
        return "采样位置变化会影响增减方向，优先复核边界。"
    if row["positions"] < 2:
        return "仅原位置满足观测条件。"
    return "通过筛选的各位置变化方向一致。"


def result(data, zone_id, key):
    zone = data["zones"][zone_id]
    row = next(p for p in usable_periods(zone) if p["id"] == key)
    selected = set(days(row, "before") + days(row, "after"))
    evidence = [dict(acquired_utc=a["utc"], item_id=a["id"], raster_sha256=a["raster_sha256"],
                     valid_pixels=obs["n"]) for a,obs in zip(data["assets"],zone["observations"])
                if obs["daily"] and obs["date"] in selected]
    return dict(label=zone["label"], basis=context(zone), total=len(zone["points"]),
                points=[zone["points"][i] for i in row["samples"]], comparison=row,
                sensitivity=interpretation(row), protocol={k:v for k,v in data.items() if k not in ("assets","zones")}), evidence
