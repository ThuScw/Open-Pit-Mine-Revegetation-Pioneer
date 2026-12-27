"""Compute local Sentinel-2 samples for the narrow or ambiguously located outlines.

Run from the project root with runtime/python/python.exe -X utf8 tools/local_samples.py.
Read-only with respect to the project boundaries, assessment cores and scene ledger.
"""
from datetime import date
from hashlib import sha256
from pathlib import Path
import json
import warnings

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom, transform

ROOT = Path(__file__).resolve().parents[1]
MIN_COUNT = 25
MIN_COVER = .70
MAX_DAYS = 3
MIN_PAIRS = 2
SEASONS = {"summer": ("夏季", (6, 7, 8)), "october": (" 10 月", (10,))}
SHIFTS = [(0, 0)] + [(y, x) for y in range(-3, 4) for x in range(-3, 4) if 0 < x*x+y*y <= 9]
NAMES = {"road-w1200-e100": "沿线样带", "repair-works": "附图样区", "north-w200-e2000": "北帮样区"}


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def coordinates(feature, src):
    # Work directly in metres. The road can only support a strip on the drawing:
    # half a pixel diagonal guarantees a complete square lies inside the outline.
    geom = transform_geom("EPSG:4326", src.crs, feature["geometry"])
    if geom["type"] != "Polygon" or src.crs.to_epsg() != 32651 or src.res != (10, 10):
        raise ValueError("采样范围或网格发生变化")
    i, j = np.where(geometry_mask([geom], src.shape, src.transform, invert=True))
    x, y = src.transform * (j + .5, i + .5)
    d = np.full_like(x, np.inf)
    for ring in geom["coordinates"]:
        for (u, v), (a, b) in zip(ring, ring[1:]):
            dx, dy = a-u, b-v
            if dx == dy == 0:
                continue
            t = np.clip(((x-u)*dx + (y-v)*dy)/(dx*dx+dy*dy), 0, 1)
            d = np.minimum(d, np.hypot(x-u-t*dx, y-v-t*dy))
    props = feature["properties"]
    margin = props["spatial_uncertainty_m"]
    if margin != 30 or props["eligible"]:
        raise ValueError("请重新核对分区条件")
    road = props["id"] == "road-w1200-e100"
    use = d >= (np.sqrt(50) if road else margin)
    if np.any(d >= margin) == road or not use.any():
        raise ValueError("参考图形发生变化")
    r, c = i[use], j[use]
    if min(r.min(), c.min(), src.height-1-r.max(), src.width-1-c.max()) < 3:
        raise ValueError("平移范围超出影像")
    lon, lat = transform(src.crs, "EPSG:4326", x[use], y[use])
    xy = [[round(a, 8), round(b, 8)] for a, b in zip(lon, lat)]
    return r, c, xy


def candidate_dates(days, first, last, months):
    def phase(year):
        return [(s, date(2000, int(s[5:7]), int(s[8:]))) for s in days
                if int(s[:4]) == year and int(s[5:7]) in months]
    return sorted((abs((d-e).days), a, b) for a, d in phase(first) for b, e in phase(last)
                  if abs((d-e).days) <= MAX_DAYS)


def compare(values, candidates):
    # For each pixel prefer identical month/day. Every day can contribute once
    # per pixel. Select pairs by calendar distance and validity, never by greenness.
    shape = next(iter(values.values())).shape[1:]
    used = {}
    matched, pairs = [], []
    for gap, a, b in candidates:
        ok = np.isfinite(values[a]).all(axis=0) & np.isfinite(values[b]).all(axis=0)
        for day in (a, b):
            ok &= ~used.setdefault(day, np.zeros(shape, bool))
        if not ok.any():
            continue
        used[a] |= ok
        used[b] |= ok
        matched.append(np.where(ok, np.stack([values[a], values[b]]), np.nan))
        pairs.append((a, b, ok[0]))
    if not matched:
        return {"n": 0, "usable": False}
    stack = np.stack(matched)
    common = np.isfinite(stack[:, 0, 0]).sum(axis=0) >= MIN_PAIRS
    counts = common.sum(axis=1)
    supported = (counts >= MIN_COUNT) & (counts >= shape[1]*MIN_COVER)
    result = {"n": int(counts[0]), "usable": bool(supported[0])}
    if not supported[0]:
        return result
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="All-NaN slice encountered")
        med = np.nanmedian(stack, axis=0)
    delta = med[1]-med[0]
    changes = [float(delta[0,i][common[i]].mean()) for i in np.flatnonzero(supported)]
    samples = np.flatnonzero(common[0])
    def avg(layer):
        return round(float(layer[0, samples].mean()), 4)
    result.update(pixel_delta_pp=np.round(delta[0,0,samples],4).tolist(),
                  before_pct=avg(med[0,0]), after_pct=avg(med[1,0]), delta_pp=avg(delta[0]),
                  ndvi_fvc_delta_pp=avg(delta[1]), samples=samples.tolist(),
                  shift_min_pp=round(min(changes), 4), shift_max_pp=round(max(changes), 4),
                  positions=len(changes), tested=len(SHIFTS),
                  pairs=[dict(before=a, after=b, n=int(mask[samples].sum()))
                         for a,b,mask in pairs if mask[samples].any()])
    return result


def main(root=ROOT):
    coverage = root/"data/coverage"
    study = root/"data/xilutian21"
    zones = study/"design_zones.geojson"
    manifest = read(coverage/"assessment.json")
    ledger = coverage/"passes.json"
    if digest(ledger) != manifest["ledger_sha256"]:
        raise ValueError("过境台账校验失败")
    features = {f["id"]: f for f in read(zones)["features"] if not f["properties"]["eligible"]}
    if features.keys() != NAMES.keys():
        raise ValueError("请重新核对采样对象")
    base = study/"fcover"
    paths = {r["item_id"]: base/r["raster"] for r in read(base/"comparison.json")["observations"]}
    for folder in (coverage/"snap", root/"data/remote23/extra"):
        for path in sorted(folder.glob("*.json")):
            item = read(path)
            paths[item["item_id"]] = folder/item["raster"]
    rows = [s for s in read(ledger) if s["source"]=="s2" and s["status"]!="missing"]
    if len(rows) != manifest["sources"]["s2"]["downloaded"] or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("过境记录不一致")
    with rasterio.open(paths[rows[0]["id"]]) as src:
        grid = src.crs, src.transform, src.shape
        coords = {k:coordinates(f,src) for k,f in features.items()}
    values = {k:{} for k in features}
    obs = {k:[] for k in features}
    support = {}
    assets = []
    for row in rows:
        day = row["utc"][:10]
        path = paths[row["id"]]
        if digest(path) != row["raster_sha256"]:
            raise ValueError("盖度产品校验失败 "+row["id"])
        with rasterio.open(path) as src:
            if (src.crs, src.transform, src.shape) != grid:
                raise ValueError("场景网格不一致")
            raster = src.read((1, 2), masked=True).astype("float64").filled(np.nan)
        if int(np.isfinite(raster).all(axis=0).sum()) != row["valid"]:
            raise ValueError("场景计数与台账不符 "+row["id"])
        index = len(assets)
        assets.append({k:row[k] for k in ("id","utc","raster_sha256")})
        chosen = day not in support or row["valid"] > rows[support[day]]["valid"]
        if chosen:
            support[day] = index
        for k,(r,c,_) in coords.items():
            pixels = raster[:,r,c]
            valid = np.isfinite(pixels).all(axis=0)
            n = int(valid.sum())
            obs[k].append(dict(date=day, satellite=row["id"][:3], n=n,
                               snap=round(float(pixels[0,valid].mean()),4) if n else None))
            if chosen and int(day[5:7]) in (6,7,8,10):
                values[k][day] = np.stack([raster[:,r+y,c+x] for y,x in SHIFTS], axis=1)
    first, last = int(manifest["start"][:4]), int(manifest["end"][:4])
    periods = [(year-1,year) for year in range(last,first,-1)] + [(2021,2025),(2021,2026)]
    data = dict(ledger_sha256=manifest["ledger_sha256"], zones_sha256=digest(zones),
                snap_commit=manifest["snap_commit"], min_pixels=MIN_COUNT, min_fraction=MIN_COVER,
                max_days=MAX_DAYS, min_pairs=MIN_PAIRS, pixel_m=10, shift_radius_m=30,
                assets=assets, zones={})
    for k, series in values.items():
        props = features[k]["properties"]
        rows = obs[k]
        for index, row in enumerate(rows):
            row["daily"] = support[row["date"]] == index
        site = dict(label=NAMES[k], points=coords[k][2], observations=rows, periods=[],
                    ratio=round(100*props["core_area_ha"]/props["geometry_area_ha"],2),
                    offset_m=props["report_center_to_reference_m"])
        for before,after in periods:
            for code,(title, months) in SEASONS.items():
                dates = candidate_dates(series,before,after,months)
                result = compare(series, dates)
                if result["usable"]:
                    exact = compare(series, [pair for pair in dates if pair[0] == 0])
                    result["same_day"] = {key:exact.get(key) for key in ("n","usable","delta_pp")}
                result.update(id=f"local-{code}-{before}-{after}", label=f"{before}—{after} 年{title}",
                              months=list(months))
                site["periods"].append(result)
        data["zones"][k] = site
        print(k,len(site["points"]),sum(bool(v["n"]) for v in rows),flush=True)
        for p in site["periods"]:
            if p["usable"] or '2026' in p["id"] or '2021-2025' in p["id"]:
                print(p["id"],p["n"],*(p.get(f) for f in ("before_pct","after_pct","delta_pp","ndvi_fvc_delta_pp","positions","shift_min_pp","shift_max_pp")),flush=True)
    file = coverage/"local_samples.json"
    tmp = file.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",",":"))+"\n",encoding="utf8")
    tmp.replace(file)


if __name__ == "__main__":
    main()
