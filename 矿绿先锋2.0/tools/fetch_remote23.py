"""Crop published Copernicus DSM and CLCD references without pulling national mosaics."""
from pathlib import Path
import sys

import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds, transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from satellite_sources import _RangeFile

OUT = ROOT / "data" / "remote23"
BOUNDS = (123.831, 41.817, 123.939, 41.870)
SOURCES = {
    "dsm": ("https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com/"
            "Copernicus_DSM_COG_10_N41_00_E123_00_DEM/Copernicus_DSM_COG_10_N41_00_E123_00_DEM.tif"),
    **{f"clcd{year}": f"https://zenodo.org/api/records/18180184/files/CLCD_v01_{year}_albert.tif/content"
       for year in range(2018, 2026)},
    **{f"io{y}": f"https://lulctimeseries.blob.core.windows.net/lulctimeseriesv003/lc{y}/51T_{y}0101-"
                   + (f"{y}1231" if y>=2024 else f"{y+1}0101") + ".tif" for y in (2021,2025)},
}


class CropReader(_RangeFile):
    block_size = 512 * 1024
    budget = 48 * 1024**2


def crop(key):
    url = SOURCES[key]
    reader = CropReader(url)

    def opener(path, mode="rb"):
        if path != "source.tif" or mode not in ("r", "rb"):
            raise FileNotFoundError(path)
        reader.seek(0)
        return reader

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open("source.tif", opener=opener) as source:
            bounds = transform_bounds("EPSG:4326", source.crs, *BOUNDS)
            window = from_bounds(*bounds, source.transform).round_offsets().round_lengths()
            values = source.read(1, window=window, masked=True)
            if not values.count():
                raise ValueError("Published dataset contains no visible values in the study extent")
            profile = dict(driver="GTiff", width=values.shape[1], height=values.shape[0], count=1,
                           dtype=source.dtypes[0], crs=source.crs, nodata=source.nodata,
                           transform=transform(window, source.transform), compress="deflate")
    target = (ROOT/"data/coverage" if key.startswith("io") else OUT) / f"{key}.tif"
    target.parent.mkdir(exist_ok=True,parents=True)
    temp = target.with_suffix(".part.tif")
    with rasterio.open(temp, "w", **profile) as destination:
        destination.write(values, 1, masked=True)
        destination.update_tags(source=url, crop_bbox_wgs84=",".join(map(str, BOUNDS)))
    temp.replace(target)
    print(key, target.stat().st_size, flush=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    from tools.cog_tiles import Pool, sat
    sat._OPENER = Pool()
    for key in sys.argv[1:] or SOURCES:
        crop(key)
