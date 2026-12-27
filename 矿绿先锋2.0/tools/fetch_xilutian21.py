"""Fetch fixed, public satellite products for the West Open Pit 2.1 study."""
import argparse
import hashlib
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds, transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from satellite_sources import _RangeFile, import_scene

OUT = ROOT / "data" / "xilutian21"
BBOX = (123.838, 41.822, 123.932, 41.865)
SOURCES = {
    "worldcover2021": "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N39E123_Map.tif",
    "worldcover2020": "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v100/2020/map/ESA_WorldCover_10m_2020_v100_N39E123_Map.tif",
    "canopy_native": "https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float/chm/130332220.tif",
}
SCENES = (
    "S2A_MSIL2A_20210518T023551_N0500_R089_T51TWG_20230223T223801",
    "S2A_MSIL2A_20210717T023551_N0500_R089_T51TWG_20230208T070718",
    "S2A_MSIL2A_20210727T023551_N0500_R089_T51TWG_20230220T162612",
    "S2B_MSIL2A_20211020T023729_N0500_R089_T51TWG_20230116T022441",
    "S2C_MSIL2A_20250527T023551_N0511_R089_T51TWG_20250527T062713",
    "S2B_MSIL2A_20250711T023529_N0511_R089_T51TWG_20250711T043913",
    "S2C_MSIL2A_20251024T023801_N0511_R089_T51TWG_20251024T061200",
)


def sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


class ReferenceRangeReader(_RangeFile):
    """The canopy mosaic is organized in long compressed strips, not square tiles."""
    block_size = 4 * 1024**2
    budget = 240 * 1024**2


def crop_reference(key):
    target = OUT / (key + ".tif")
    tmp = target.with_suffix(".part.tif")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="75",
                      GDAL_HTTP_MAX_RETRY="3", GDAL_HTTP_RETRY_DELAY="2"):
        reader = ReferenceRangeReader(SOURCES[key])
        def opener(path, mode="rb"):
            if path != "reference.tif" or mode not in ("r", "rb"):
                raise FileNotFoundError(path)
            reader.seek(0)
            return reader
        with rasterio.open("reference.tif", opener=opener) as ds:
            bounds = transform_bounds("EPSG:4326", ds.crs, *BBOX)
            window = from_bounds(*bounds, ds.transform)
            x, y = math.floor(window.col_off), math.floor(window.row_off)
            w = math.ceil(window.col_off + window.width) - x
            h = math.ceil(window.row_off + window.height) - y
            subset = Window(x, y, w, h)
            if subset.intersection(Window(0, 0, ds.width, ds.height)) != subset:
                raise ValueError("研究范围超出来源瓦片")
            arr = ds.read(1, window=subset, masked=True)
            if arr.count() == 0:
                raise ValueError("研究范围全部缺测")
            profile = dict(driver="GTiff", count=1, dtype=ds.dtypes[0], width=w, height=h,
                           transform=transform(subset, ds.transform), crs=ds.crs,
                           nodata=ds.nodata, tiled=True, compress="deflate")
            with rasterio.open(tmp, "w", **profile) as out:
                out.write(arr.filled(0), 1)
                out.update_tags(source=SOURCES[key])
                if np.ma.getmaskarray(arr).any():
                    out.write_mask((~np.ma.getmaskarray(arr)).astype("uint8") * 255)
    tmp.replace(target)
    print(key, target.stat().st_size, flush=True)


def structure():
    # Average over native canopy pixels. A valid zero records zero modelled height.
    left, bottom, right, top = transform_bounds("EPSG:4326", "EPSG:32651", *BBOX)
    grid = from_origin(10 * math.ceil(left / 10), 10 * math.floor(top / 10), 10, 10)
    w, h = int((right - grid.c) // 10), int((grid.f - bottom) // 10)
    outpath = OUT / "canopy_structure.tif"
    with rasterio.open(OUT / "canopy_native.tif") as src:
        canopy = src.read(1, masked=True)
        valid = ~np.ma.getmaskarray(canopy)
        args = dict(src_crs=src.crs, src_transform=src.transform, dst_crs="EPSG:32651",
                    dst_transform=grid, resampling=Resampling.average, dst_nodata=-9999)
        profile = dict(driver="GTiff", count=3, dtype="float32", width=w, height=h,
                       transform=grid, crs="EPSG:32651", nodata=-9999, tiled=True, compress="deflate")
        tmp = outpath.with_suffix(".part.tif")
        with rasterio.open(tmp, "w", **profile) as dst:
            layers = (("mean_height_m", canopy.data), ("fraction_height_ge_5m", canopy.data >= 5),
                      ("valid_fraction", valid))
            for i, (name, layer) in enumerate(layers, start=1):
                arr = layer.astype("float32")
                if i < 3:
                    arr[~valid] = -9999
                out = np.zeros((h, w), dtype="float32")
                reproject(arr, out, src_nodata=-9999, **args)
                dst.write(out, i)
                dst.set_band_description(i, name)
        tmp.replace(outpath)


def references():
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(crop_reference, SOURCES))
    structure()
    metadata = {
        "bbox_wgs84": BBOX, "sources": SOURCES,
        "worldcover2021": {"product": "ESA WorldCover 2021 v200", "license": "CC BY 4.0",
                           "source_documentation": "https://esa-worldcover.org/en/data-access",
                           "use": "2021 annual land-cover map from Sentinel-1/2; shared S2 inputs; not field truth."},
        "canopy_native": {"product": "WRI / Meta High Resolution Canopy Height Maps v1",
                          "license": "CC BY 4.0", "source_documentation": "https://registry.opendata.aws/dataforgood-fb-forests/",
                          "acquisition": "Historical Maxar Vivid mosaic; 80% of global imagery from 2018–2020. Local date unresolved.",
                          "unit": "estimated metres, integer heights; non-masked zeros retained"},
        "canopy_structure": {"crs": "EPSG:32651", "pixel_m": 10, "bands": [
            "mean estimated height (m)", "fraction of valid area at estimated height >= 5 m",
            "fraction of source support valid"], "method": "area average of source samples, edge grid cropped inward",
            "use": "Historical tree structure reference; low height includes shrubs, herbs and bare land."},
        "sha256": {p.name: sha(p) for p in (OUT / f"{k}.tif" for k in (*SOURCES, "canopy_structure"))},
    }
    (OUT / "reference_manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def spectral(scene):
    item = import_scene(OUT / "imagery", "s2", scene, list(BBOX))
    print(item["scene_id"], item["crop_sha256"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("references", "spectral"))
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.part == "references":
        references()
    else:
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(spectral, SCENES))
