"""Offline evaluation of official SNAP FCOVER weights for the West Open Pit."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
from xml.etree import ElementTree
import zlib

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.warp import reproject, transform, transform_geom
from scipy.ndimage import binary_dilation


STUDY = Path(__file__).resolve().parent / "data" / "xilutian21"
BANDS = "B03", "B04", "B08"
SCL_BAD = (0, 1, 2, 3, 7, 8, 9, 10, 11)
FCOVER_DESCRIPTION = "SNAP_FCOVER_percent"
BASELINE_DESCRIPTION = "NDVI_FVC_010_080_percent_paired"
DIFFERENCE_DESCRIPTION = "SNAP_minus_NDVI_FVC_percentage_points"
FLAG_DESCRIPTION = "quality_code"
QUALITY = {"source_unusable": 0, "geometry_unresolved": 1, "outside_reflectance_domain": 2,
           "outside_angle_domain": 3, "extreme_output_rejected": 4, "valid": 5,
           "clipped_low_to_zero": 6, "clipped_high_to_one": 7}
RECENT_PAIRS = (
    ("autumn_2025_2026", "秋季同日", "2025-10-19", "2026-10-19"),
    ("november_2025_2026", "落叶后同日", "2025-11-23", "2026-11-23"),
    ("summer_2025_2026", "盛夏同期", "2025-08-15", "2026-08-20"),
    ("spring_2025_2026", "春季同日", "2025-05-12", "2026-05-12"),
)
TIME_PAIRS = (
    ("spring", "2021-05-18", "2025-05-27"),
    ("summer", "2021-07-17", "2025-07-11"),
    ("summer_alt", "2021-07-27", "2025-07-11"),
    ("autumn", "2021-10-20", "2025-10-24"),
)
FCOVER_COLORS = ((0, (106, 82, 55)), (50, (216, 215, 112)), (100, (28, 107, 61)))
DIFFERENCE_COLORS = ((-40, (148, 37, 36)), (0, (246, 246, 242)), (40, (36, 91, 147)))
NODATA = -9999.0


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def write_json(path, contents):
    path.write_text(json.dumps(contents, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")


class Fcover:
    """ATBD's normalized inputs, tanh hidden layer, linear output and LUT."""

    def __init__(self, directory):
        self.directory = directory
        self.normal = self.read("Normalisation")
        self.denormal = self.read("Denormalisation")
        self.domain = self.read("DefinitionDomain_MinMax")
        self.grid = self.read("DefinitionDomain_Grid").astype(int)
        self.tolerance, self.lower, self.upper = self.read("ExtremeCases")
        self.hidden_weights = self.read("Weights_Layer1_Neurons")
        self.hidden_bias = self.read("Weights_Layer1_Bias")
        self.output_weights = self.read("Weights_Layer2_Neurons")
        self.output_bias = float(self.read("Weights_Layer2_Bias"))
        self.occupied = np.zeros((12, 12, 12), dtype=bool)
        self.occupied[tuple(self.grid.T)] = True

    def read(self, name):
        return np.loadtxt(self.directory / f"FCOVER_{name}", delimiter=",")

    def raw(self, rows):
        lo, hi = self.normal.T
        prepared = 2 * (rows - lo) / (hi - lo) - 1
        hidden = np.tanh(prepared @ self.hidden_weights.T + self.hidden_bias)
        output = hidden @ self.output_weights + self.output_bias
        lo, hi = self.denormal
        return (output + 1) / 2 * (hi - lo) + lo

    def predict(self, rows):
        lower, upper = self.domain
        spectral = rows[:, :3]
        spectral_in_range = np.all((spectral >= lower) & (spectral <= upper), axis=1)
        lut_ok = np.zeros(len(rows), dtype=bool)
        bins = np.floor(10 * (spectral[spectral_in_range] - lower) / (upper - lower) + 1).astype(int)
        lut_ok[spectral_in_range] = self.occupied[tuple(bins.T)]
        angle_min, angle_max = self.normal[3:].T
        angle_ok = np.all((rows[:, 3:] >= angle_min) & (rows[:, 3:] <= angle_max), axis=1)
        model_ok = lut_ok & angle_ok
        values = np.full(len(rows), np.nan)
        codes = np.full(len(rows), QUALITY["outside_reflectance_domain"], dtype="uint8")
        codes[lut_ok & ~angle_ok] = QUALITY["outside_angle_domain"]
        values[model_ok] = self.raw(rows[model_ok])
        severe = model_ok & ((values < self.lower - self.tolerance) | (values > self.upper + self.tolerance))
        low = model_ok & ~severe & (values < self.lower)
        high = model_ok & ~severe & (values > self.upper)
        codes[model_ok] = QUALITY["valid"]
        codes[low] = QUALITY["clipped_low_to_zero"]
        codes[high] = QUALITY["clipped_high_to_one"]
        codes[severe] = QUALITY["extreme_output_rejected"]
        values[low], values[high], values[severe] = self.lower, self.upper, np.nan
        return values, codes

    def verify(self):
        original = self.read("TestCases")
        if original.shape[1] == 7:
            # TestCases output is rounded and includes SNAP's extreme-value clipping.
            expected = original[:, 6]
            actual = self.raw(original[:, :6]).clip(self.lower, self.upper)
            error = float(np.max(np.abs(expected - actual)))
            if error > 5e-5:
                raise ValueError(f"Official FCOVER target mismatch {self.directory}: {error}")
            golden = {"rows": len(expected), "max_absolute_error": error}
        else:
            golden = {"rows": 0, "reason": "Distributed table does not have six 10 m inputs and one target",
                      "distributed_columns": original.shape[1]}

        # Scalar evaluation independently checks the NumPy orientation and arithmetic for each model.
        lower, upper = self.normal.T
        rng = np.random.default_rng(20210717)
        samples = rng.uniform(lower, upper, size=(32, len(lower)))
        expected = []
        for sample in samples:
            normalized = [2 * (value - lo) / (hi - lo) - 1 for value, lo, hi in zip(sample, lower, upper)]
            hidden = [math.tanh(math.fsum(weight * x for weight, x in zip(neuron, normalized)) + bias)
                      for neuron, bias in zip(self.hidden_weights, self.hidden_bias)]
            output = math.fsum(weight * x for weight, x in zip(self.output_weights, hidden)) + self.output_bias
            lo, hi = self.denormal
            expected.append((output + 1) * (hi - lo) / 2 + lo)
        error = float(np.max(np.abs(expected - self.raw(samples))))
        if error > 1e-12:
            raise ValueError(f"Scalar FCOVER mismatch {self.directory}: {error}")
        return {"official_reference_cases": golden, "scalar_cases": len(samples), "scalar_max_absolute_error": error}


def interpolate_angle(element, x, y, *, skip_empty=False):
    step_x = float(element.findtext("COL_STEP"))
    step_y = float(element.findtext("ROW_STEP"))
    values = np.array([np.fromstring(line.text, sep=" ") for line in element.findall("Values_List/VALUES")])
    cols = x / step_x
    rows = y / step_y
    j, i = np.floor(cols).astype(int), np.floor(rows).astype(int)
    if np.any(j < 0) or np.any(i < 0) or np.any(j + 1 >= values.shape[1]) or np.any(i + 1 >= values.shape[0]):
        raise ValueError("Raster centres are outside the angle grid")
    if not np.isfinite(values[i.min():i.max() + 2, j.min():j.max() + 2]).any():
        if skip_empty:
            return None
        return np.full((len(rows), cols.size), np.nan)
    wx, wy = cols - j, rows - i
    # Many raster rows share one pair of angle nodes. Interpolate those rows once.
    offset = i.min()
    rows = np.arange(offset, i.max()+2)[:, None]
    strip = (1 - wx) * values[rows, j] + wx * values[rows, j + 1]
    return (1 - wy) * strip[(i-offset).ravel()] + wy * strip[(i-offset+1).ravel()]


def scene_angles(path, profile):
    root = ElementTree.parse(path).getroot()
    origin = root.find('.//Geoposition[@resolution="10"]')
    coordinates = profile["transform"]
    if coordinates.b != 0 or coordinates.d != 0 or coordinates.a != 10 or coordinates.e != -10:
        raise ValueError("An unrotated native 10 m Sentinel-2 grid is required")
    x = coordinates.c + (np.arange(profile["width"])[None, :] + 0.5) * coordinates.a - float(origin.findtext("ULX"))
    y = float(origin.findtext("ULY")) - coordinates.f - (np.arange(profile["height"])[:, None] + 0.5) * coordinates.e
    solar = root.find(".//Sun_Angles_Grid")
    sun_zenith = interpolate_angle(solar.find("Zenith"), x, y)
    sun_azimuth = interpolate_angle(solar.find("Azimuth"), x, y)
    # Read the 13 per-band view directions, as used by SNAP's view angle mean bands.
    view_zenith, view_azimuth, detector_ids = [], [], set()
    shape = profile["height"], profile["width"]
    for band in range(13):
        zenith = np.full(shape, np.nan)
        azimuth = np.full(shape, np.nan)
        coverage = np.zeros(shape, dtype="uint8")
        for detector in root.findall(f'.//Viewing_Incidence_Angles_Grids[@bandId="{band}"]'):
            z = interpolate_angle(detector.find("Zenith"), x, y, skip_empty=True)
            if z is None:
                continue
            a = interpolate_angle(detector.find("Azimuth"), x, y)
            has_values = np.isfinite(z) & np.isfinite(a)
            if has_values.any():
                detector_ids.add(int(detector.get("detectorId")))
                zenith[has_values], azimuth[has_values] = z[has_values], a[has_values]
                coverage += has_values
        # A seam would require the original detector footprint raster to disambiguate it.
        zenith[coverage != 1], azimuth[coverage != 1] = np.nan, np.nan
        view_zenith.append(zenith)
        view_azimuth.append(azimuth)
    view_z = np.mean(view_zenith, axis=0)
    view_a = np.mean(view_azimuth, axis=0)
    features = [np.cos(np.deg2rad(a)) for a in (view_z, sun_zenith, sun_azimuth - view_a)]
    obtainable = np.all(np.isfinite(features), axis=0)
    mn_mx = {name: [float(a[obtainable].min()), float(a[obtainable].max())] if obtainable.any() else None
             for name, a in (("sun_zenith", sun_zenith), ("sun_azimuth", sun_azimuth),
                             ("view_zenith_mean", view_z), ("view_azimuth_mean", view_a))}
    return features, {"valid_pixels": int(obtainable.sum()), "detector_ids": sorted(detector_ids), "degrees_min_max": mn_mx}


def read_scene(directory, info):
    reflectance, profile = [], None
    for name in BANDS:
        band = info["bands"][name]
        path = directory / band["file"]
        if sha(path) != band["sha256"]:
            raise ValueError(f"Spectral checksum mismatch: {path}")
        with rasterio.open(path) as dataset:
            if profile is None:
                profile = dataset.profile.copy()
            for key in ("crs", "transform", "width", "height"):
                if dataset.profile[key] != profile[key]:
                    raise ValueError(f"Band grid mismatch for {path}")
            values = dataset.read(1, masked=True).astype(np.float64).filled(np.nan)
            reflectance.append(values * band["scale"] + band["offset"])

    scl_info = info["bands"]["SCL"]
    scl_path = directory / scl_info["file"]
    if sha(scl_path) != scl_info["sha256"]:
        raise ValueError(f"SCL checksum mismatch: {scl_path}")
    clear = np.zeros((profile["height"], profile["width"]), dtype="uint8")
    with rasterio.open(scl_path) as dataset:
        scl = dataset.read(1, masked=True).filled(0)
        # Apply the same land selection and cloud-neighbour screen as the study on SCL's native grid.
        clear_native = np.isin(scl, (4, 5)) & ~binary_dilation(np.isin(scl, SCL_BAD))
        reproject(source=clear_native.astype("uint8"), destination=clear,
                  src_transform=dataset.transform, src_crs=dataset.crs,
                  dst_transform=profile["transform"], dst_crs=profile["crs"], src_nodata=0, dst_nodata=0,
                  resampling=Resampling.nearest)
    clear = clear.astype(bool)
    clear &= np.all(np.isfinite(reflectance), axis=0)
    clear &= (reflectance[1] + reflectance[2]) > 0.01
    return reflectance, clear, profile


def zone_masks(zones, profile):
    shape = profile["height"], profile["width"]
    for zone in zones:
        props = zone["properties"]
        geom = props.get("analysis_geometry") if props.get("eligible") else None
        mask = None
        if geom:
            projected = transform_geom("EPSG:4326", profile["crs"], geom)
            mask = rasterize([(projected, 1)], out_shape=shape, transform=profile["transform"],
                             all_touched=False, dtype="uint8").astype(bool)
        yield props["id"], mask


def summarize(selected, clear, predicted, baseline, flags):
    count = int(selected.sum())
    clear_count = int((selected & clear).sum())
    paired = selected & np.isfinite(predicted) & np.isfinite(baseline)
    paired_count = int(paired.sum())
    p, b = predicted[paired], baseline[paired]
    return {
        "pixels": count, "clear_source_pixels": clear_count, "paired_pixels": paired_count,
        "paired_ha": round(paired_count / 100, 3),
        "paired_fraction_of_scope": round(paired_count / count, 6) if count else None,
        "paired_fraction_of_clear": round(paired_count / clear_count, 6) if clear_count else None,
        "official_fcover_mean_pct": round(float(p.mean()), 4) if paired_count else None,
        "ndvi_fvc_mean_pct": round(float(b.mean()), 4) if paired_count else None,
        "delta_mean_pp": round(float((p - b).mean()), 4) if paired_count else None,
        "delta_mae_pp": round(float(np.abs(p - b).mean()), 4) if paired_count else None,
        "quality_pixel_counts": {name: int((selected & (flags == code)).sum()) for name, code in QUALITY.items()},
    }


def save_raster(path, profile, inputs, scene_id, snap_commit):
    profile.update(driver="GTiff", count=4, dtype="float32", nodata=NODATA, tiled=True, compress="deflate")
    with rasterio.open(path, "w", **profile) as out:
        for i, (data, name) in enumerate(zip(inputs, (FCOVER_DESCRIPTION, BASELINE_DESCRIPTION,
                                                       DIFFERENCE_DESCRIPTION, FLAG_DESCRIPTION)), start=1):
            out.write(np.where(np.isfinite(data), data, NODATA).astype("float32"), i)
            out.set_band_description(i, name)
        out.update_tags(source_scene_id=scene_id, snap_auxdata_commit=snap_commit,
                        quality_legend=json.dumps(QUALITY))


def preview_legend(stops, unit, meaning):
    return {"unit": unit, "meaning": meaning, "nodata": "transparent",
            "scale": [{"value": number, "color": "#{:02x}{:02x}{:02x}".format(*rgb)} for number, rgb in stops]}


def save_preview(path, data, stops):
    bounds, colours = zip(*stops)
    rgb = np.zeros((*data.shape, 4), dtype="uint8")
    valid = np.isfinite(data)
    for channel in range(3):
        rgb[..., channel][valid] = np.interp(data[valid], bounds, np.array(colours)[:, channel]).astype("uint8")
    rgb[..., 3][valid] = 255
    height, width = data.shape
    scanlines = b"".join(b"\x00" + row.tobytes() for row in rgb)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    with path.open("wb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n")
        for kind, contents in ((b"IHDR", header), (b"IDAT", zlib.compress(scanlines)), (b"IEND", b"")):
            stream.write(struct.pack(">I", len(contents)))
            stream.write(kind + contents)
            stream.write(struct.pack(">I", zlib.crc32(kind + contents)))


def corners_wgs84(profile):
    affine = profile["transform"]
    width, height = profile["width"], profile["height"]
    eastings, northings = zip(*(affine * cell for cell in ((0, 0), (width, 0), (width, height), (0, height))))
    lon, lat = transform(profile["crs"], "EPSG:4326", list(eastings), list(northings))
    return [[round(x, 10), round(y, 10)] for x, y in zip(lon, lat)]


def process_scene(directory, destination, manifest, models, zones, *, previews=True):
    scene = load_json(directory / "scene.json")
    item_id = scene["item_id"]
    xml_info = manifest["inputs"][item_id]
    xml = destination / xml_info["file"]
    if sha(xml) != xml_info["sha256"]:
        raise ValueError(f"Angle metadata checksum mismatch {xml}")
    model_id = f"{item_id.split('_')[0]}_10m"
    bands, clear, profile = read_scene(directory, scene)
    if not previews and not clear.any():
        angles = [np.full(clear.shape, np.nan)] * 3
        angle_metadata = {"status": "no_clear_input"}
    else:
        angles, angle_metadata = scene_angles(xml, profile)
    geometry_ok = np.all(np.isfinite(angles), axis=0)
    features = np.moveaxis(np.array(bands + angles), 0, -1)
    valid = clear & geometry_ok
    values, flags = models[model_id].predict(features[valid])
    flag_layer = np.full(clear.shape, QUALITY["source_unusable"], dtype="uint8")
    flag_layer[clear & ~geometry_ok] = QUALITY["geometry_unresolved"]
    flag_layer[valid] = flags
    retrieved = np.full(clear.shape, np.nan)
    retrieved[valid] = values * 100
    with np.errstate(divide="ignore", invalid="ignore"):
        denominator = bands[2] + bands[1]
        ndvi = np.divide(bands[2] - bands[1], denominator, out=np.full(clear.shape, np.nan), where=denominator != 0)
    baseline = np.clip((ndvi - 0.10) / 0.70, 0, 1) * 100
    baseline[~np.isfinite(retrieved)] = np.nan
    delta = retrieved - baseline

    raster_directory = destination / "rasters"
    raster_directory.mkdir(exist_ok=True)
    stem = item_id[:3] + "_" + scene["acquired_utc"][:10]
    raster = raster_directory / f"{stem}.tif"
    save_raster(raster, profile.copy(), (retrieved, baseline, delta, flag_layer), scene["scene_id"], manifest["snap_commit"])
    preview = raster_directory / f"{stem}_fcover.png"
    difference = raster_directory / f"{stem}_difference.png"
    if previews:
        save_preview(preview, retrieved, FCOVER_COLORS)
        save_preview(difference, delta, DIFFERENCE_COLORS)
    zone_stats = {zone_id: summarize(mask, clear, retrieved, baseline, flag_layer) if mask is not None else None
                  for zone_id, mask in zone_masks(zones, profile)}
    coverage = summarize(np.ones(clear.shape, dtype=bool), clear, retrieved, baseline, flag_layer)
    return {
        "scene_id": scene["scene_id"], "item_id": item_id, "acquired_utc": scene["acquired_utc"], "model": model_id,
        "angle_source": xml_info, "angle_geometry": angle_metadata, "extent": coverage, "zones": zone_stats,
        "raster": raster.relative_to(destination).as_posix(), "raster_sha256": sha(raster),
        "fcover_preview": preview.relative_to(destination).as_posix() if previews else None,
        "delta_preview": difference.relative_to(destination).as_posix() if previews else None,
        "fcover_preview_legend": preview_legend(FCOVER_COLORS, "%", "SNAP FCOVER green ground cover"),
        "delta_preview_legend": preview_legend(DIFFERENCE_COLORS, "percentage points", "SNAP FCOVER minus NDVI FVC"),
        "corners_wgs84": corners_wgs84(profile), "corners_order": "NW NE SE SW [longitude, latitude]",
        "crs": str(profile["crs"]), "transform": list(profile["transform"])[:6],
        "width": profile["width"], "height": profile["height"],
    }


def compare_dates(scenes, zones, destination, pairs=TIME_PAIRS):
    by_date = {scene["acquired_utc"][:10]: scene for scene in scenes}
    output = []
    for season, before, after in pairs:
        if before not in by_date or after not in by_date:
            continue
        first, last = (by_date[date] for date in (before, after))
        with rasterio.open(destination / first["raster"]) as old, rasterio.open(destination / last["raster"]) as new:
            if (old.crs, old.transform, old.shape) != (new.crs, new.transform, new.shape):
                raise ValueError(f"Pair is not on one native 10 m grid: {before} and {after}")
            old_fcover, old_baseline = old.read((1, 2), masked=True).astype(np.float64).filled(np.nan)
            new_fcover, new_baseline = new.read((1, 2), masked=True).astype(np.float64).filled(np.nan)
            profile = old.profile
        common = np.isfinite(old_fcover) & np.isfinite(old_baseline) & np.isfinite(new_fcover) & np.isfinite(new_baseline)
        change = (new_fcover - old_fcover, new_baseline - old_baseline)
        measurements = {}
        scopes = [("archive_extent", np.ones(common.shape, dtype=bool)), *zone_masks(zones, profile)]
        for scope, mask in scopes:
            overlap = common & mask if mask is not None else np.zeros_like(common)
            count = int(overlap.sum())
            if not count:
                measurements[scope] = None
                continue
            fcover, baseline = (layer[overlap] for layer in change)
            measurements[scope] = {"common_pixels": count, "common_ha": round(count / 100, 3),
                                   "common_fraction_of_scope": round(count / int(mask.sum()), 6),
                                   "snap_change_mean_pp": round(float(fcover.mean()), 4),
                                   "ndvi_fvc_change_mean_pp": round(float(baseline.mean()), 4),
                                   "mean_difference_of_change_pp": round(float((fcover - baseline).mean()), 4),
                                   "mean_abs_difference_of_change_pp": round(float(np.abs(fcover - baseline).mean()), 4)}
        output.append({"comparison": season, "before_scene_id": first["scene_id"], "after_scene_id": last["scene_id"],
                       "before_date": before, "after_date": after, "scopes": measurements})
    return output


def run(study):
    destination = study / "fcover"
    manifest = load_json(destination / "source_manifest.json")
    for file, digest in manifest["official_auxdata_sha256"].items():
        if sha(destination / file) != digest:
            raise ValueError(f"Official auxiliary file checksum mismatch: {file}")
    models = {name: Fcover(destination / "official_auxdata" / name) for name in ("S2A_10m", "S2B_10m", "S2C_10m")}
    tests = {name: model.verify() for name, model in models.items()}
    zones_path = study / "design_zones.geojson"
    zones = load_json(zones_path)["features"] if zones_path.is_file() else []
    directories = sorted((study / "imagery" / "data" / "imported").glob("*/scene.json"))
    scenes = [process_scene(path.parent, destination, manifest, models, zones) for path in directories
              if load_json(path)["item_id"] in manifest["inputs"]]
    if len(scenes) != len(manifest["inputs"]):
        raise ValueError("Scene inputs differ from the official-angle manifest")
    report = {"method": "snap_fcover_10m", "snap_commit": manifest["snap_commit"], "raster_scale_m": 10,
              "unit": "percent green fractional cover", "quality_codes": QUALITY, "model_verification": tests,
              "zone_source_sha256": sha(zones_path) if zones else None,
              "zone_measurement": "eligible analysis_geometry pixel-centre area; paired valid cells only",
              "interpretation": "Cross-method agreement on shared Sentinel-2 inputs; accuracy requires field reference.",
              "time_pairs": compare_dates(scenes, zones, destination),
              "observations": sorted(scenes, key=lambda row: row["acquired_utc"])}
    write_json(destination / "comparison.json", report)
    for row in report["observations"]:
        fields = row["extent"]
        print(row["item_id"], fields["paired_pixels"], fields["official_fcover_mean_pct"], fields["ndvi_fvc_mean_pct"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, default=STUDY, help="Path to the West Open Pit study archive")
    run(parser.parse_args().study)
