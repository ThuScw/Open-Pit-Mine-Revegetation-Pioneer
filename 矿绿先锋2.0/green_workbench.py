"""2.0 API operations. Raster calculations stay separate from HTTP and SQLite."""
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import uuid

from seasonal import make_outlook
from green_context import period_summaries, reference_match, peer_comparison, seasonal_deviation
from product_availability import combined_availability, product_availability


BEIJING = dt.timezone(dt.timedelta(hours=8))
CACHE_VERSION = "v2.0.1"


def parse_acquisition(stamp):
    if not isinstance(stamp, str):
        raise ValueError("缺少原始影像采集时刻")
    instant = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("采集时刻缺少时区")
    return instant.astimezone(dt.timezone.utc)


def time_bins(rows, hours, day=None):
    """Bins use Beijing civil time. An explicit day includes its empty windows."""
    if hours not in (1, 2, 3, 6, 12, 24):
        raise ValueError("分窗小时数须为 1、2、3、6、12 或 24")
    groups = {}
    if day:
        midnight = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), BEIJING)
        groups = {midnight + dt.timedelta(hours=h): [] for h in range(0, 24, hours)}
    for row in rows:
        if not row.get("acquired_at"):
            continue
        local = parse_acquisition(row["acquired_at"]).astimezone(BEIJING)
        if day and local.date().isoformat() != day:
            continue
        start = local.replace(hour=local.hour // hours * hours, minute=0, second=0, microsecond=0)
        groups.setdefault(start, []).append(row)
    return [{"start": start.isoformat(), "end": (start + dt.timedelta(hours=hours)).isoformat(),
             "count": len(items), "valid_count": sum(r.get("ndvi") is not None for r in items),
             "observations": [r["scene_id"] for r in items]} for start, items in sorted(groups.items())]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def plot_bbox(plot):
    points = plot["geometry"]["coordinates"][0]
    return [min(x for x, _ in points), min(y for _, y in points),
            max(x for x, _ in points), max(y for _, y in points)]


def flatten_observation(row, scene, inventory=None):
    acquired = parse_acquisition(scene["acquired_at"])
    metrics = row.get("metrics") or {}
    indices = metrics.get("indices") or {}
    item = {**scene, **row, "scene_id": scene["scene_id"], "acquired_at": acquired.isoformat(),
            "beijing_time": acquired.astimezone(BEIJING).isoformat(),
            "date": acquired.astimezone(BEIJING).date().isoformat(), "platform": scene["platform"]}
    source_tiles = row.get("provenance", {}).get("contributing_scenes") or []
    if source_tiles:
        item.update(combined_availability((inventory or {}).get(tile["scene_id"], {}) for tile in source_tiles))
    for key in ("savi", "evi2", "ndre", "bsi", "fvc"):
        index = indices.get(key) or {}
        item[key] = index.get("median") if isinstance(index, dict) else None
    fvc_pct = metrics.get("mean_fvc_pct")
    if fvc_pct is not None:
        item["fvc"] = fvc_pct / 100
    return item


def inventory_record(meta):
    return {"scene_id": meta.get("scene_id") or meta["id"], "acquired_at": meta.get("acquired_utc") or meta["datetime"],
            "platform": meta["platform"], "collection": meta.get("source"), "tile": meta.get("tile"),
            "asset_id": meta.get('asset_item_id'), "bbox": meta.get("bbox_wgs84") or meta.get("bbox"),
            "resolution_m": meta.get("pixel_m"), "integrity": meta.get("sha256") or fingerprint(meta),
            "kind": "imported", **product_availability(meta)}


def series_key(algorithm_hash, plot, inventory):
    return fingerprint([CACHE_VERSION, algorithm_hash, plot["geometry"], plot.get("target_fvc"),
                        plot.get("exclusions"), [(s["scene_id"], s["integrity"], s["available_at"],
                                                  s["available_basis"]) for s, _ in inventory]])


class GreenWorkbench:
    def __init__(self, app):
        self.app = app
        self.root = app.root.resolve()
        self.algorithm_hash = fingerprint([hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                                           for name in ("green_workbench.py", "greening_pixels.py", "product_availability.py")])
        self.series_lock = threading.Lock()
        self.inventory_lock = threading.Lock()
        self.archive = []
        for path in sorted((self.root / "data/raw/crops").glob("*.json")):
            meta = json.loads(path.read_text(encoding="utf-8"))
            key = meta["item_id"]
            self.archive.append(({
                "scene_id": key, "acquired_at": meta["datetime"], "platform": key.split("_")[0],
                "collection": "sentinel-2-l2a", "tile": key.split("_")[1],
                "integrity": meta.get("crop_sha256"), "resolution_m": meta.get("pixel_m"),
                "bbox": meta.get("bbox_wgs84"), "kind": "archive",
                **product_availability(meta, archived=True)}, path.with_suffix(".tif")))
        self.candidates = {}

    def inventory(self, plot=None):
        from satellite_sources import list_imported
        index_path = self.root/'data/coverage/optical_index.json'
        if index_path.is_file():
            index = json.loads(index_path.read_text(encoding='utf8'))
            records = [(s,self.root/'data/imported'/s['scene_id']/'scene.json') for s in index]
            # A published full extent replaces older narrow crops and 20 m previews.
            published = {s['scene_id'].split('--')[0] for s in index}
            assets = {s['asset_id'] for s in index}
            acquisition = {(s['asset_id'][:3],s['acquired_at'][:10]) for s in index}
            records.extend((s,p) for s,p in self.archive if s['scene_id'] not in assets and
                           (s['scene_id'][:3],s['acquired_at'][:10]) not in acquisition)
        else:
            published = set()
            records = list(self.archive)
        for meta in list_imported(self.root, skip_products=published):
            key = meta.get("scene_id") or meta["id"]
            relpath = meta.get("manifest") or meta["tif"]
            path = (self.root / relpath).resolve()
            if not path.is_relative_to(self.root / "data/imported") or not path.is_file():
                continue
            records.append((inventory_record(meta), path))
        if plot:
            west, south, east, north = plot_bbox(plot)
            records = [(s, p) for s, p in records if not s.get("bbox")
                       or (west < s["bbox"][2] and east > s["bbox"][0]
                           and south < s["bbox"][3] and north > s["bbox"][1])]
        return sorted(records, key=lambda item: parse_acquisition(item[0]["acquired_at"]))

    def observations(self, plot, as_of, hours=6, day=None):
        from greening_pixels import plot_series
        cutoff = dt.date.fromisoformat(as_of)
        inventory = self.inventory(plot)
        # Precomputed default series can be reused by plots with the same footprint.
        # Cache keys include source hashes and calibration-relevant plot attributes.
        cache_key = series_key(self.algorithm_hash, plot, inventory)
        saved = self.app.state / "greening_cache" / (cache_key + ".json")
        bundled = self.root / "data/validated_series" / (cache_key + ".json")
        with self.series_lock:
            cache = bundled if bundled.is_file() else saved
            if cache.is_file():
                rows = json.loads(cache.read_text(encoding="utf-8"))
            else:
                calculated = plot_series(self.root, plot, [p for _, p in inventory]) if inventory else []
                by_id = {s["scene_id"]:s for s,_ in inventory}
                rows = [flatten_observation(r, by_id[r["scene_id"]], by_id) for r in calculated]
                saved.parent.mkdir(exist_ok=True)
                tmp = saved.with_name(uuid.uuid4().hex + ".tmp")
                try:
                    tmp.write_text(json.dumps(rows, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                    os.replace(tmp, saved)
                finally:
                    tmp.unlink(missing_ok=True)
        rows = [dict(r, cell_id=plot["id"], boundary_version=plot["version"]) for r in rows
                if dt.date.fromisoformat(r["date"]) <= cutoff]
        inventory = [(s,p) for s,p in inventory
                     if parse_acquisition(s["acquired_at"]).astimezone(BEIJING).date() <= cutoff]
        return {"plot_id": plot["id"], "as_of": as_of, "observations": rows,
                "summaries": period_summaries(rows), "baseline_comparison": seasonal_deviation(rows),
                "scenes": [s for s, _ in inventory], "bins": time_bins(rows, hours, day),
                "hours": hours, "missing_time_count": 0, "timezone": "Asia/Shanghai",
                "calibration": {"status": "assumed", "label": "默认按裸土和全覆盖植被的 NDVI 估算盖度"},
                "cache_key": cache_key}

    def compare(self, body):
        from greening_pixels import compare_plot
        from green_imagery import quicklook
        plot = self.app.plot(body.get("plot_id"))
        ids = body.get("scene_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 3 or not all(isinstance(i, str) for i in ids):
            raise ValueError("请选择一至三次有效过境")
        available = {s["scene_id"]: (s, path) for s, path in self.inventory(plot)}
        if any(key not in available for key in ids) or len(set(ids)) != len(ids):
            raise ValueError("影像重复或不在该地块的本地清单中")
        selected = [available[i] for i in ids]
        times = [parse_acquisition(s["acquired_at"]) for s, _ in selected]
        if any(b <= a for a, b in zip(times, times[1:])):
            raise ValueError("请按基期、评估期、复查期顺序选择独立过境")
        cal = body.get("calibration")
        if cal is not None and not isinstance(cal, dict):
            raise ValueError("端点设置格式无效")
        cal = dict(cal or {})
        for legacy, key in (("soil_ndvi", "ndvi_soil"), ("vegetation_ndvi", "ndvi_vegetation")):
            if legacy in cal:
                cal[key] = cal.pop(legacy)
        if body.get("threshold") is not None:
            threshold = float(body["threshold"])
            if not math.isfinite(threshold) or not 0 < threshold <= 1:
                raise ValueError("覆盖目标须大于 0 且不超过 1")
            cal["transition_fvc"] = threshold
        result = compare_plot(self.root, plot, [p for _, p in selected], calibration=cal or None)
        result["selected_scenes"] = [s for s, _ in selected]
        result["quicklooks"] = [quicklook(self.root, path, plot) for _, path in selected]
        result["plot_name"] = plot["name"]
        return result

    def outlook(self, plot, as_of):
        bundle = self.observations(plot, as_of)
        # Use one optical product family to avoid introducing a cross-product
        # shift or double-counting an S2 acquisition also distributed as HLS.
        native = [r for r in bundle["observations"] if "hls" not in (r.get("collection") or "").lower()]
        result = make_outlook(native, as_of, plot, require_availability=True)
        result["series_family"] = "Sentinel-2 L2A"
        peers = [(other,self.observations(other,as_of)["observations"]) for other in self.app.plots()
                 if reference_match(plot, other, as_of)]
        result["peer_comparison"] = peer_comparison(native, peers)
        if any(r["n"] and r["mae"] >= r["baseline_mae"] for r in result["backtests"]):
            result["recommendations"].append("部分预测期的平均误差达到或超过历年峰值中位数法，可在回测表中比较各期误差。")
        return result

    def discover(self, body):
        from satellite_sources import discover
        plot = self.app.plot(body.get("plot_id"))
        source = body.get("source")
        aliases = {"sentinel-2": ["s2"], "s2": ["s2"], "hls": ["hls-l30", "hls-s30"],
                   "hls-l30": ["hls-l30"], "hls-s30": ["hls-s30"]}
        if source not in aliases:
            raise ValueError("未知卫星产品")
        limit = int(body.get("limit", 12))
        if not 1 <= limit <= 50:
            raise ValueError("单次目录结果数量应为 1–50")
        items = []
        for collection in aliases[source]:
            for hit in discover(collection, plot_bbox(plot), body.get("start"), body.get("end"), limit):
                item = {k: v for k, v in hit.items() if k not in ("assets", "href", "links")}
                item.update(source=collection, scene_id=hit["id"],
                            acquired_at=hit.get("acquired_utc") or hit.get("datetime"))
                items.append(item)
        items.sort(key=lambda r: r["acquired_at"], reverse=True)
        items = items[:limit]
        with self.inventory_lock:
            # Discard older discovery results for this plot, bound memory across requests.
            self.candidates = {k: v for k, v in self.candidates.items() if k[0] != plot["id"]}
            for item in items:
                self.candidates[(plot["id"], item["source"], item["id"])] = plot["version"]
        return {"items": items, "plot_id": plot["id"]}

    def import_job(self, body):
        from satellite_sources import import_scene
        plot = self.app.plot(body.get("plot_id"))
        key = (plot["id"], body.get("source"), body.get("id"))
        with self.inventory_lock:
            if self.candidates.get(key) != plot["version"]:
                raise ValueError("请先为当前地块检索该景影像")
        job_id = uuid.uuid4().hex
        entry = {"label": "获取卫星影像", "scene_id": key[2], "plot_id": plot["id"],
                 "created": dt.datetime.now(dt.timezone.utc).isoformat()}
        with self.app.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():
                raise ValueError("已有作业在运行，请稍后重试")
            db.execute("INSERT INTO jobs VALUES(?,?,?)", (job_id, "running", json.dumps(entry)))

        def worker():
            try:
                meta = import_scene(self.root, key[1], key[2], plot_bbox(plot))
                entry["log"] = "影像已写入本地，可选择对应采集日期复算。"
                entry["imported_id"] = meta.get("scene_id") or meta.get("id")
                status = "succeeded"
            except Exception as error:
                status = "failed"
                entry["log"] = str(error)[:500]
            with self.app.db() as db:
                db.execute("UPDATE jobs SET status=?,body=? WHERE id=?",
                           (status, json.dumps(entry, ensure_ascii=False), job_id))
        threading.Thread(target=worker, daemon=True).start()
        return {"id": job_id, "status": "running"}

    def job(self, job_id):
        with self.app.db() as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            raise ValueError("作业不存在")
        return {**json.loads(job["body"]), "id": job_id, "status": job["status"]}
