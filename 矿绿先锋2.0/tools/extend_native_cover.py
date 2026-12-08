"""Rebuild the added 10 m cover scenes, retaining the exact source crops and geometry."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from satellite_sources import EARTH_SEARCH, _crop_band, _json, _s2_scene
from xilutian_fcover import Fcover, load_json, process_scene, sha, write_json
from fetch_xilutian21 import BBOX

STUDY = ROOT / "data/xilutian21"
DEST = ROOT / "data/remote23"
# Archived clear observations across northern leaf-out, summer and senescence.
# The first downloads fill the largest acquisition gaps. Optional dates may also be specified.
DATES = ("2024-07-11", "2025-07-06", "2026-07-21", "2025-08-15", "2026-08-20",
         "2022-07-12", "2023-07-12", "2020-07-22", "2022-05-18", "2023-05-18",
         "2024-05-17", "2022-10-25", "2023-10-20", "2024-10-19")


def acquire(record):
    path = Path(record["path"])
    if path.suffix == ".json":
        mirror_id = load_json(ROOT / path)["asset_item_id"]
    else:
        mirror_id = record["scene_id"]
    extra = DEST / "extra"
    stem = f"{mirror_id[:3]}_{record['date']}"
    output = extra / (stem + ".json")
    if output.is_file():
        saved = load_json(output)
        if sha(extra / saved["raster"]) == saved["raster_sha256"]:
            return stem
    native = DEST / "native" / mirror_id
    native.mkdir(parents=True, exist_ok=True)
    catalog = EARTH_SEARCH + "/collections/sentinel-2-l2a/items/" + mirror_id
    item = _json(catalog)
    product_id = item["properties"]["s2:product_uri"].removesuffix(".SAFE")
    info = _s2_scene({**item, "id": product_id}, item)
    if info["acquired_utc"][:10] != record["date"]:
        raise ValueError(f"Acquisition mismatch for {mirror_id}")
    band_index = native / "scene.json"
    if band_index.is_file():
        scene = load_json(band_index)
    else:
        bands = dict(_crop_band(native, name, info["assets"][name], BBOX, None, None)
                     for name in ("B03", "B04", "B08", "SCL"))
        scene = {"item_id": product_id, "scene_id": mirror_id, "acquired_utc": info["acquired_utc"],
                 "asset_catalog": catalog, "asset_item_id": mirror_id, "bbox_wgs84": list(BBOX),
                 "boa_offset_applied": info["boa_offset_applied"], "bands": bands}
        write_json(band_index, scene)
    metadata = extra / "metadata"
    metadata.mkdir(parents=True, exist_ok=True)
    xml = metadata / (mirror_id + ".xml")
    url = item["assets"]["granule_metadata"]["href"]
    if not xml.exists():
        with urlopen(url, timeout=75) as response:
            xml.write_bytes(response.read())
    base = STUDY / "fcover"
    manifest = {"snap_commit": load_json(base / "source_manifest.json")["snap_commit"],
                "inputs": {product_id: {"file": xml.relative_to(extra).as_posix(), "sha256": sha(xml),
                                       "stac_item": catalog, "url": url}}}
    model_id = product_id[:3] + "_10m"
    model = Fcover(base / "official_auxdata" / model_id)
    result = process_scene(native, extra, manifest, {model_id: model}, load_json(STUDY / "design_zones.geojson")["features"])
    for field in ("raster", "fcover_preview", "delta_preview"):
        old = extra / result[field]
        old.replace(extra / old.name)
        result[field] = old.name
    result["native_record"] = band_index.relative_to(DEST).as_posix()
    result["native_record_sha256"] = sha(band_index)
    write_json(output, result)
    return stem


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dates", nargs="*")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--remaining", action="store_true",
                        help="Acquire the other dates in the published 90-pass inventory.")
    args = parser.parse_args()
    records = {s["date"]: s for s in load_json(STUDY / "assessment.json")["scenes"]}
    def run(day):
        for attempt in range(3):
            try:
                print(acquire(records[day]), flush=True)
                return
            except (OSError, RuntimeError) as error:
                if attempt == 2:
                    raise
                print(f"{day}: {error}; retry", flush=True)
                time.sleep(2 ** attempt)
    days = args.dates or DATES
    if args.remaining:
        original = {r["acquired_utc"][:10] for r in load_json(STUDY / "fcover/comparison.json")["observations"]}
        days = sorted(records.keys() - original - set(DATES))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(run, days))


if __name__ == "__main__":
    main()
