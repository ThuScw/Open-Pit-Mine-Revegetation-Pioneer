"""West Open Pit fractional-cover analysis on the archived Sentinel-2 grid."""
from functools import lru_cache
from base64 import b64encode
import csv
import ctypes
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import uuid
from xml.etree import ElementTree

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import from_origin, rowcol, xy
from rasterio.warp import reproject, transform, transform_geom

from version import VERSION
from xilutian_fcover import QUALITY, RECENT_PAIRS, read_scene

CHANGE_PP = 10
LOW_COVER_PCT = 30
CLASS_COVER_PCT = 30
MIN_MATCH_DAYS = 3
METHODS = {
    "snap": "SNAP FCOVER",
    "ndvi": "NDVI 固定端点（0.10 / 0.80）",
    "terrain_ndvi": "约束地形 C 校正试验 + NDVI 固定端点",
}
CHANGE_CLASSES = {1: "增加", 2: "损失", 3: "稳定"}
WORLD_COVER = {10: "乔木", 20: "灌木", 30: "草地", 40: "农地", 50: "建成地",
               60: "裸地／稀疏植被", 70: "冰雪", 80: "永久水体", 90: "草本湿地",
               95: "红树林", 100: "苔藓／地衣"}
CLCD = {1: "农地", 2: "林地", 3: "灌木", 4: "草地", 5: "水体", 6: "冰雪",
        7: "裸地", 8: "不透水面", 9: "湿地"}
SPRING = ("2021-05-18", "2025-05-27")
SUMMER = ("2021-07-17", "2025-07-11")
ALT = "2021-07-27"
AUTUMN = ("2021-10-20", "2025-10-24")
ALL_DATES = tuple(sorted((*SPRING, *SUMMER, ALT, *AUTUMN)))
DEFAULT_PAIR = "summer_2021_2025"
PAIRS = (
    (DEFAULT_PAIR, "盛夏主对照", (SUMMER[0],), (SUMMER[1],), SUMMER),
    ("summer_alternative", "盛夏备用基期", (ALT,), (SUMMER[1],), (ALT, SUMMER[1])),
    ("summer_fixed_main", "固定足迹 · 主基期", (SUMMER[0],), (SUMMER[1],), (*SUMMER, ALT)),
    ("summer_fixed_alt", "固定足迹 · 备用基期", (ALT,), (SUMMER[1],), (*SUMMER, ALT)),
    ("summer_multi", "盛夏两景基期均值", (SUMMER[0], ALT), (SUMMER[1],), (*SUMMER, ALT)),
    ("spring", "春末物候对照", (SPRING[0],), (SPRING[1],), SPRING),
    ("autumn", "秋季物候对照", (AUTUMN[0],), (AUTUMN[1],), AUTUMN),
    ("three_season", "三季等权 · 固定足迹", (SPRING[0], SUMMER[0], AUTUMN[0]),
     (SPRING[1], SUMMER[1], AUTUMN[1]), (*SPRING, *SUMMER, *AUTUMN)),
)
PAIR_BY_ID = {pair[0]: pair for pair in PAIRS}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rounded(value, places=4):
    return round(float(value), places) if np.isfinite(value) else None


def distribution(values):
    if not values.size:
        return dict.fromkeys(("mean", "p10", "p50", "p90"))
    p10, p50, p90 = np.percentile(values, (10, 50, 90))
    return dict(mean=rounded(values.mean()), p10=rounded(p10), p50=rounded(p50), p90=rounded(p90))


def bands_on_grid(path, profile, method=Resampling.nearest):
    with rasterio.open(path) as src:
        out = np.full((profile["height"], profile["width"]), np.nan, dtype="float32")
        reproject(src.read(1, masked=True).astype("float32").filled(np.nan), out,
                  src_transform=src.transform, src_crs=src.crs, src_nodata=np.nan,
                  dst_transform=profile["transform"], dst_crs=profile["crs"], dst_nodata=np.nan,
                  resampling=method)
    return out


def geometry_parts(geometry):
    if not isinstance(geometry, dict):
        raise ValueError("边界须为 WGS84 GeoJSON Polygon 或 MultiPolygon")
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon":
        coordinates = [coordinates]
    elif geometry_type != "MultiPolygon":
        raise ValueError("边界须为 WGS84 GeoJSON Polygon 或 MultiPolygon")
    if not isinstance(coordinates, list) or not coordinates or len(coordinates) > 100:
        raise ValueError("边界须包含 1–100 个面")
    return coordinates


def validate_geometry(geometry):
    from server import geometry as validate_ring

    polygons = geometry_parts(geometry)
    vertices = 0
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise ValueError("每个面至少须有一个外环")
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4:
                raise ValueError("边界环须闭合并至少有三个顶点")
            vertices += len(ring)
            if vertices > 5000:
                raise ValueError("边界最多支持 5000 个顶点")
            validate_ring({"type": "Polygon", "coordinates": [ring]})
    # Verify hole placement and overlapping components with the bundled GEOS library.
    from green_geometry import _library
    geos = _library()
    valid = geos.GEOSisValid_r
    valid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    valid.restype = ctypes.c_char
    coordinates = ", ".join("(" + ", ".join(
        "(" + ", ".join(f"{x} {y}" for x, y in ring) + ")" for ring in poly) + ")" for poly in polygons)
    context = geos.GEOS_init_r()
    reader = geos.GEOSWKTReader_create_r(context)
    handle = geos.GEOSWKTReader_read_r(context, reader, f"MULTIPOLYGON ({coordinates})".encode("ascii"))
    try:
        if not handle or valid(context, handle) != b"\x01":
            raise ValueError("边界拓扑无效，请检查孔洞、相交及重复面")
    finally:
        if handle:
            geos.GEOSGeom_destroy_r(context, handle)
        geos.GEOSWKTReader_destroy_r(context, reader)
        geos.GEOS_finish_r(context)
    return geometry


def projected_area_ha(geom):
    def ring_area(ring):
        points = np.asarray(ring, dtype=float)[:, :2]
        points -= points[0].copy()
        return abs(np.dot(points[:-1, 0], points[1:, 1]) -
                   np.dot(points[:-1, 1], points[1:, 0])) / 2

    return sum(ring_area(poly[0]) - sum(ring_area(ring) for ring in poly[1:])
               for poly in geometry_parts(geom)) / 10000


def bbox_intersection_area_ha(geometry, bounds):
    from green_geometry import _library

    lib = _library()
    intersection = lib.GEOSIntersection_r
    intersection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    intersection.restype = ctypes.c_void_p
    area = lib.GEOSArea_r
    area.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_double)]
    area.restype = ctypes.c_int
    polygon = ", ".join("(" + ", ".join(
        "(" + ", ".join(f"{x} {y}" for x, y in ring) + ")" for ring in poly) + ")"
        for poly in geometry_parts(geometry))
    left, bottom, right, top = bounds
    box = f"POLYGON (({left} {bottom}, {right} {bottom}, {right} {top}, {left} {top}, {left} {bottom}))"
    ctx = lib.GEOS_init_r()
    reader = lib.GEOSWKTReader_create_r(ctx)
    inputs = [lib.GEOSWKTReader_read_r(ctx, reader, description.encode("ascii"))
              for description in (f"MULTIPOLYGON ({polygon})", box)]
    result = None
    try:
        if all(inputs):
            result = intersection(ctx, *inputs)
            value = ctypes.c_double()
            if result and area(ctx, result, ctypes.byref(value)):
                return rounded(value.value / 10000)
        return None
    finally:
        for handle in (*inputs, result):
            if handle:
                lib.GEOSGeom_destroy_r(ctx, handle)
        lib.GEOSWKTReader_destroy_r(ctx, reader)
        lib.GEOS_finish_r(ctx)


def fvc(ndvi):
    return np.clip((ndvi - .10) / .70, 0, 1) * 100


def normalized_difference(nir, red):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(nir + red > .01, (nir - red) / (nir + red), np.nan)


def terrain_surface(root, profile):
    dsm = root / "data" / "remote23" / "dsm.tif"
    if dsm.exists():
        # Derivatives are calculated at the DSM's nominal 30 m working support.
        with rasterio.open(dsm) as source:
            from rasterio.warp import calculate_default_transform
            grid, width, height = calculate_default_transform(source.crs, profile["crs"],
                                                               source.width, source.height, *source.bounds,
                                                               resolution=30)
        meta = dict(crs=profile["crs"], width=width, height=height, transform=grid)
        elevation = bands_on_grid(dsm, meta, Resampling.bilinear)
    else:
        mesh = read_json(root / "web" / "assets" / "terrain.json")
        left, _, _, top = mesh["bounds_utm"]
        step = mesh["mesh_step_m"]
        grid = from_origin(left - step / 2, top + step / 2, step, step)
        meta = dict(crs=mesh["crs"], transform=grid)
        elevation = np.array(mesh["elevations_m"], dtype="float32").reshape(mesh["height"], mesh["width"])
    spacing = grid.a
    south, east = np.gradient(elevation, spacing, spacing)
    relief = np.full_like(elevation, np.nan)
    # Neighbourhood-relative height from supported DSM cells.
    from scipy.ndimage import uniform_filter
    good = np.isfinite(elevation)
    count = uniform_filter(good.astype("float32"), size=5, mode="constant")
    np.divide(uniform_filter(np.where(good, elevation, 0), size=5, mode="constant"),
              count, out=relief, where=count > 0)
    relative = np.where(count >= .8, elevation - relief, np.nan)
    output = {}
    for key, source in (("east", east), ("south", south), ("position", relative)):
        layer = np.full((profile["height"], profile["width"]), np.nan, dtype="float32")
        reproject(source, layer, src_crs=meta["crs"], src_transform=grid, src_nodata=np.nan,
                  dst_crs=profile["crs"], dst_transform=profile["transform"], dst_nodata=np.nan,
                  resampling=Resampling.bilinear)
        output[key] = layer
    output["slope"] = np.rad2deg(np.arctan(np.hypot(output["east"], output["south"])))
    output["aspect"] = np.mod(np.rad2deg(np.arctan2(-output["east"], output["south"])), 360)
    output["spacing"] = spacing
    return output


def terrain_correct(red, nir, clear, landcover, terrain, zenith, azimuth):
    east, south = (terrain[key] for key in ("east", "south"))
    zenith, azimuth = np.deg2rad([zenith, azimuth])
    cos_z = np.cos(zenith)
    cosine = (cos_z - east * np.sin(zenith) * np.sin(azimuth) +
              south * np.sin(zenith) * np.cos(azimuth)) / np.sqrt(1 + east**2 + south**2)
    corrected = np.full(red.shape, np.nan, dtype="float32")
    coefficients = []
    for class_id in (10, 20, 30, 40, 50, 60):
        fit = (landcover == class_id) & clear & (cosine >= .2)
        x = cosine[fit]
        if x.size < 200 or np.std(x) < .035:
            continue
        xm = x - x.mean()
        factors = []
        for band in (red, nir):
            y = band[fit]
            slope = np.dot(xm, y - y.mean()) / np.dot(xm, xm)
            intercept = y.mean() - slope * x.mean()
            factors.append(float(intercept / slope) if slope > .005 and intercept >= 0 else None)
        if any(coeff is not None for coeff in factors):
            adjusted = [band[fit] * (cos_z + coeff) / (x + coeff) if coeff is not None else band[fit]
                        for band, coeff in zip((red, nir), factors)]
            corrected[fit] = fvc(normalized_difference(adjusted[1], adjusted[0]))
            coefficients.append({"worldcover_code": class_id, "pixels": int(x.size),
                                 "c_red": rounded(factors[0]) if factors[0] is not None else None,
                                 "c_nir": rounded(factors[1]) if factors[1] is not None else None})
    return corrected, cosine, coefficients


class Archive:
    def __init__(self, root):
        self.root = root
        self.study = root / "data" / "xilutian21"
        fcover = self.study / "fcover"
        self.features = read_json(self.study / "design_zones.geojson")["features"]
        self.scenes = {}
        self.values = {}
        self.flags = {}
        self.illumination = {}
        self.landsat = {}
        self.extra = {}
        self.pair_options = dict(PAIR_BY_ID)
        self.coverage_dir = root/"data/coverage"
        assessment = self.coverage_dir/"assessment.json"
        self.campaign = read_json(assessment) if assessment.exists() else None
        if self.campaign:
            years = self.campaign["years"]
            first, last = (tuple(years[y]["dates"]) for y in ("2021","2025"))
            if len(first)>=2 and len(last)>=2:
                self.pair_options["summer_census"] = ("summer_census","盛夏全过境 · 逐像元中位数",first,last,first+last)
        comparison = read_json(fcover / "comparison.json")
        originals = {}
        for path in sorted((self.study / "imagery" / "data" / "imported").glob("*/scene.json")):
            info = read_json(path)
            originals[info["item_id"]] = (path.parent, info)
        for scene in comparison["observations"]:
            day = scene["acquired_utc"][:10]
            raster = fcover / scene["raster"]
            with rasterio.open(raster) as source:
                snap, ndvi, quality = source.read((1, 2, 4), masked=True).astype("float32").filled(np.nan)
                if self.scenes:
                    if any(source.profile[key] != self.profile[key] for key in ("transform", "crs", "width", "height")):
                        raise ValueError("FCOVER 资料的原生网格不一致")
                else:
                    self.profile = source.profile.copy()
                    self.shape = snap.shape
                    self.bounds = source.bounds
                    self.pixel_ha = abs(source.transform.a * source.transform.e) / 10000
                    self.worldcover = bands_on_grid(self.study / "worldcover2021.tif", self.profile)
                    self.terrain = terrain_surface(root, self.profile)
                self.values[day] = {"snap": snap, "ndvi": ndvi}
                self.flags[day] = quality
            self.scenes[day] = {"date": day, "scene_id": scene["scene_id"], "item_id": scene["item_id"],
                                "acquired_utc": scene["acquired_utc"], "raster_sha256": scene["raster_sha256"],
                                "source": "Copernicus Sentinel-2 L2A", "methods": ["snap", "ndvi"]}
            if scene["item_id"] in originals:
                src, info = originals[scene["item_id"]]
                (_, red, nir), clear, profile = read_scene(src, info)
                if any(profile[key] != self.profile[key] for key in ("transform", "crs", "width", "height")):
                    raise ValueError("地形对照使用的原始波段网格与覆盖产品不同")
                xml = ElementTree.parse(fcover / scene["angle_source"]["file"])
                angle = xml.find(".//Mean_Sun_Angle")
                self.values[day]["ndvi_clear"] = np.where(clear, fvc(normalized_difference(nir, red)), np.nan)
                if angle is not None:
                    corrected, illumination, coefficients = terrain_correct(
                        red, nir, clear, self.worldcover, self.terrain,
                        float(angle.findtext("ZENITH_ANGLE")), float(angle.findtext("AZIMUTH_ANGLE")))
                    self.values[day]["terrain_ndvi"] = corrected
                    self.illumination[day] = illumination
                    self.scenes[day]["methods"].extend(["ndvi_clear", "terrain_ndvi"])
                    self.scenes[day]["terrain_coefficients"] = coefficients
        phase_gaps = set()
        # The ledger counts distinct satellites. Date-only analyses choose the
        # acquisition with most usable pixels if two satellites cross on one day.
        support = {}
        for path in sorted((root / "data" / "remote23" / "extra").glob("*.json")):
            scene = read_json(path)
            day = scene.get("acquired_utc", "")[:10]
            raster = path.with_suffix(".tif")
            count = scene["extent"]["paired_pixels"]
            if not day or day in self.values or not raster.exists() or count <= support.get(day,-1):
                continue
            support[day] = count
            phase_gaps.discard(day)
            fractions = [z["paired_fraction_of_scope"] or 0 for z in scene["zones"].values() if z]
            if not fractions or np.median(fractions) < .8:
                phase_gaps.add(day)
            self.extra[day] = raster
            self.scenes[day] = {"date": day, "scene_id": scene["scene_id"], "item_id": scene["item_id"],
                                "acquired_utc": scene["acquired_utc"], "raster_sha256": scene["raster_sha256"],
                                "source": "Copernicus Sentinel-2 L2A / " + ("Planetary Computer"
                                    if "blob.core.windows.net" in scene["angle_source"].get("url","") else "Earth Search"),
                                "methods": ["snap", "ndvi"]}
        self.scenes = dict(sorted(self.scenes.items()))
        self.phase_dates = {phase: {} for phase in ("spring", "summer", "autumn")}
        for day in self.scenes:
            month = int(day[5:7])
            phase = ("spring" if month == 5 or (month == 6 and day[-2:] <= "15") else
                     "summer" if month == 7 or (month == 8 and day[-2:] <= "15") else
                     "autumn" if month == 10 else None)
            if phase and day not in phase_gaps:
                self.phase_dates[phase].setdefault(day[:4], []).append(day)
        other_summer = [day for day in self.phase_dates["summer"].get("2025", []) if day != SUMMER[1]]
        if other_summer:
            before = SUMMER[0], ALT
            after = SUMMER[1], min(other_summer, key=lambda day: abs(date.fromisoformat(day).day -
                                                                    date.fromisoformat(SUMMER[1]).day)
                                  + 31 * abs(int(day[5:7]) - int(SUMMER[1][5:7])))
            self.pair_options["summer_balanced"] = (
                "summer_balanced", "盛夏双年多景均值", before, after, (*before, *after))
        for phase, (base, assessed) in zip(self.phase_dates, (SPRING, SUMMER, AUTUMN)):
            start = date.fromisoformat(base)
            for year, days in self.phase_dates[phase].items():
                if year <= "2021" or year == "2025":
                    continue
                day = min(days, key=lambda d: abs(date.fromisoformat(d).timetuple().tm_yday - start.timetuple().tm_yday))
                pair_id = f"{phase}_2021_{year}"
                self.pair_options[pair_id] = (pair_id, f"{base[5:]} 物候窗口 · 2021—{year}",
                                              (base,), (day,), (base, day))
        recent = {}
        for name, label, first, last in RECENT_PAIRS:
            if first in self.scenes and last in self.scenes:
                recent[name] = (name, label, (first,), (last,), (first, last))
        if self.campaign:
            first, last = (tuple(self.campaign["years"][y]["dates"]) for y in ("2025","2026"))
            if min(len(first), len(last)) >= 2:
                name = "summer_census_2026"
                recent[name] = (name, "盛夏多景合成", first, last, first+last)
        self.pair_options = {**recent, **self.pair_options}
        self.default_pair_id = next(iter(self.pair_options))
        for year in (2021, 2025):
            path = root / "data" / "remote23" / f"clcd{year}.tif"
            if path.is_file():
                self.landsat[year] = path
        provenance = root / "data" / "remote23" / "sources.json"
        self.provenance = read_json(provenance) if provenance.is_file() else {}
        background = self.provenance.get("sources", {}).get("substrate_background", {})
        self.substrate = []
        for box in background.get("boxes", []):
            left, bottom, right, top = box["bounds"]
            geom = {"type": "Polygon", "coordinates": [[(left, bottom), (right, bottom),
                      (right, top), (left, top), (left, bottom)]]}
            self.substrate.append((box["name"], self.mask(geom)[0]))

    def mask(self, geometry):
        grid = self.profile
        geom = transform_geom("EPSG:4326", grid["crs"], geometry)
        selected = geometry_mask([geom], out_shape=self.shape, transform=grid["transform"], invert=True)
        return selected, projected_area_ha(geom)

    def area(self, mask):
        return rounded(mask.sum() * self.pixel_ha)

    @lru_cache(maxsize=12)
    def extra_bands(self, day):
        with rasterio.open(self.extra[day]) as src:
            if any(src.profile[key] != self.profile[key] for key in ("transform", "crs", "width", "height")):
                raise ValueError(f"扩展场景 {day} 的原生网格未对齐")
            snap, ndvi, flags = src.read((1, 2, 4), masked=True).astype("float32").filled(np.nan)
        quality = np.where(np.isfinite(flags), flags, 255).astype("uint8")
        return {"snap": snap, "ndvi": ndvi}, quality

    def scene_arrays(self, day):
        return (self.values[day], self.flags[day]) if day in self.values else self.extra_bands(day)

    def pair_spec(self, pair_id):
        if pair_id.startswith("custom:"):
            dates = pair_id.split(":")[1:]
            if len(dates) != 2 or any(day not in self.scenes for day in dates) or dates[0] >= dates[1]:
                raise ValueError("请选择较早和较晚的两个归档日期")
            return pair_id, "自选过境对照", (dates[0],), (dates[1],), tuple(dates)
        if pair_id not in self.pair_options:
            raise ValueError("请选择已归档的日期组合")
        return self.pair_options[pair_id]

    def pairs(self, pair_id):
        _, _, before_dates, after_dates, required = self.pair_spec(pair_id)
        if pair_id in ("summer_census", "summer_census_2026"):
            return self.census_pair(before_dates[0][:4], after_dates[0][:4])
        values = {day: self.scene_arrays(day)[0] for day in required}
        by_method = {}
        for method in METHODS:
            if any(method not in values[day] for day in required):
                continue
            common = np.logical_and.reduce([np.isfinite(values[day][method]) for day in required])
            first = np.mean([values[day][method] for day in before_dates], axis=0)
            last = np.mean([values[day][method] for day in after_dates], axis=0)
            by_method[method] = first, last, common
        return by_method

    @lru_cache(maxsize=2)
    def census_pair(self, first="2021", last="2025"):
        layers=[]
        for year in (first,last):
            path = self.coverage_dir/f"summer_{year}.tif"
            if hashlib.sha256(path.read_bytes()).hexdigest()!=self.campaign["years"][year]["sha256"]:
                raise ValueError("全过境合成文件校验未通过，请重算")
            with rasterio.open(path) as src:
                if any(src.profile[k]!=self.profile[k] for k in ("width","height","transform","crs")):
                    raise ValueError("合成网格与矿区范围不符")
                layers.append(src.read((1,2),masked=True).filled(np.nan))
        return {name:(layers[0][i],layers[1][i],np.isfinite(layers[0][i]) & np.isfinite(layers[1][i]))
                for i,name in enumerate(("snap","ndvi"))}


@lru_cache(maxsize=2)
def archive(root, inventory=()):
    return Archive(Path(root))


def codes_for(delta, common):
    if isinstance(delta, np.ndarray):
        return np.where(common, np.where(delta >= CHANGE_PP, 1, np.where(delta <= -CHANGE_PP, 2, 3)), 0)
    return 1 if delta >= CHANGE_PP else 2 if delta <= -CHANGE_PP else 3


def cover_summary(archive, values, selected):
    valid = selected & np.isfinite(values)
    area = archive.area
    supported = values[valid]
    return {
        **distribution(supported), "valid_ha": area(valid), "missing_ha": area(selected & ~valid),
        "low_cover_ha": area(valid & (values < LOW_COVER_PCT)),
        "cover_ha": rounded(supported.sum(dtype=float) * archive.pixel_ha / 100) if supported.size else None,
        "bins_ha": [rounded(count * archive.pixel_ha) for count in
                    np.histogram(supported, bins=[0, 10, 30, 50, 70, 90, 100])[0]],
    }


def change_summary(archive, first, last, common, scope):
    valid = common & scope
    before, after = first[valid], last[valid]
    delta = after - before
    gain = delta >= CHANGE_PP
    loss = delta <= -CHANGE_PP
    area = archive.area
    pixel_ha = archive.pixel_ha
    return {
        "common_pixels": int(valid.sum()), "common_ha": area(valid), "missing_ha": area(scope & ~valid),
        "before": distribution(before), "after": distribution(after), "delta": distribution(delta),
        "before_low_cover_ha": rounded((before < LOW_COVER_PCT).sum() * pixel_ha),
        "after_low_cover_ha": rounded((after < LOW_COVER_PCT).sum() * pixel_ha),
        "gain_ha": rounded(gain.sum() * pixel_ha), "loss_ha": rounded(loss.sum() * pixel_ha),
        "stable_ha": rounded((~(gain | loss)).sum() * pixel_ha),
        # Fractional green area change summed over all valid pixels, including sub-threshold changes.
        "gain_cover_ha": rounded(np.maximum(delta, 0).sum(dtype=float) * pixel_ha / 100) if delta.size else None,
        "loss_cover_ha": rounded(np.maximum(-delta, 0).sum(dtype=float) * pixel_ha / 100) if delta.size else None,
        "net_cover_ha": rounded(delta.sum(dtype=float) * pixel_ha / 100) if delta.size else None,
        "before_cover_ha": rounded(before.sum(dtype=float) * pixel_ha / 100) if before.size else None,
        "after_cover_ha": rounded(after.sum(dtype=float) * pixel_ha / 100) if after.size else None,
    }


def agreement(archive, scope, left, right):
    first, last, usable = left
    second, final, paired = right
    common = scope & usable & paired
    dl = last[common] - first[common]
    dr = final[common] - second[common]
    diff = dl - dr
    if not diff.size:
        return {"common_ha": 0, "mean_pp": None, "mae_pp": None, "rmse_pp": None, "disagreement_ha": 0}
    disagreement = (codes_for(dl, True) != codes_for(dr, True)).sum()
    return {"common_ha": archive.area(common), "mean_pp": rounded(diff.mean()),
            "mae_pp": rounded(np.abs(diff).mean()), "rmse_pp": rounded(np.sqrt(np.mean(diff**2))),
            "disagreement_ha": rounded(disagreement * archive.pixel_ha)}


def temporal(archive, scope):
    result = {}
    years = sorted({day[:4] for day in archive.scenes})
    for year in years:
        days = sorted({min(seasons[year], key=lambda option: abs(day_of_year(option) - day_of_year(base[0])))
                       for seasons, base in zip(archive.phase_dates.values(), (SPRING, SUMMER, AUTUMN))
                       if year in seasons} | {day for day in ALL_DATES if day.startswith(year)})
        if not days:
            continue
        values = {day: archive.scene_arrays(day)[0]["snap"] for day in days}
        shared = scope & np.logical_and.reduce([np.isfinite(layer) for layer in values.values()])
        result[year] = {"dates": days, "common_ha": archive.area(shared), "missing_ha": archive.area(scope & ~shared),
                        "series": [{"date": day, **distribution(values[day][shared])} for day in days]}
    result["change_common"] = {"dates": list(ALL_DATES)}
    shared = scope & np.logical_and.reduce([np.isfinite(archive.values[day]["snap"]) for day in ALL_DATES])
    result["change_common"].update(common_ha=archive.area(shared), missing_ha=archive.area(scope & ~shared),
                                   series=[{"date": day, **distribution(archive.values[day]["snap"][shared])}
                                           for day in ALL_DATES])
    result["by_season"] = {}
    for name, years in archive.phase_dates.items():
        # Match one scene per represented year to the base season's day of year.
        base = {"spring": SPRING, "summer": SUMMER, "autumn": AUTUMN}[name]
        target = date.fromisoformat(base[0]).timetuple().tm_yday
        days = [base[0] if year == "2021" else base[1] if year == "2025" else min(
            options, key=lambda option: abs(date.fromisoformat(option).timetuple().tm_yday - target))
                for year, options in sorted(years.items())]
        values = {day: archive.scene_arrays(day)[0]["snap"] for day in days}
        shared = scope & np.logical_and.reduce([np.isfinite(layer) for layer in values.values()])
        result["by_season"][name] = {"dates": days, "common_ha": archive.area(shared),
                                     "missing_ha": archive.area(scope & ~shared),
                                     "series": [{"date": day, **distribution(values[day][shared])} for day in days]}
    return result


def day_of_year(day):
    return date.fromisoformat(day).timetuple().tm_yday


def persistence(archive, scope):
    def pair_delta(days):
        before, after = [archive.values[day]["snap"] for day in days]
        return after - before

    spring, summer, autumn = [pair_delta(days) for days in (SPRING, SUMMER, AUTUMN)]
    supported = scope & np.isfinite(spring) & np.isfinite(summer) & np.isfinite(autumn)
    result = {"common_ha": archive.area(supported), "unknown_ha": archive.area(scope & ~supported),
              "dates": list(zip(SPRING, SUMMER, AUTUMN))}
    after_days = [min(options) for year, options in sorted(archive.phase_dates["summer"].items()) if year > "2025"]
    later = {day: archive.scene_arrays(day)[0]["snap"] - archive.values[SUMMER[0]]["snap"] for day in after_days}
    for direction, sign in (("gain", 1), ("loss", -1)):
        initiated = scope & (summer * sign >= CHANGE_PP)
        observed = initiated & supported
        retained = observed & (spring * sign >= CHANGE_PP) & (autumn * sign >= CHANGE_PP)
        fall_retained = observed & (autumn * sign >= CHANGE_PP)
        result[direction] = {"summer_candidate_ha": archive.area(initiated),
                             "three_season_observed_ha": archive.area(observed),
                             "three_season_unknown_ha": archive.area(initiated & ~supported),
                             "all_three_retained_ha": archive.area(retained),
                             "summer_autumn_retained_ha": archive.area(fall_retained),
                             "all_three_retention_pct": rounded(100 * retained.sum() / observed.sum())
                             if observed.any() else None}
        result[direction]["future_summer"] = []
        for day, change in later.items():
            matched = initiated & np.isfinite(change)
            still = matched & (sign * change >= CHANGE_PP)
            result[direction]["future_summer"].append(
                {"date": day, "observed_ha": archive.area(matched), "retained_ha": archive.area(still),
                 "unknown_ha": archive.area(initiated & ~matched),
                 "retention_pct": rounded(100 * still.sum() / matched.sum()) if matched.any() else None})
    return result


def strata(archive, scope, primary):
    topo = archive.terrain
    slope, aspect, position = (topo[key] for key in ("slope", "aspect", "position"))
    layers = {
        "坡度": [("缓坡 <10°", slope < 10), ("中坡 10–25°", (slope >= 10) & (slope < 25)),
               ("陡坡 ≥25°", slope >= 25), ("地形缺测", ~np.isfinite(slope))],
        "坡向": [("平缓 <5°", slope < 5), *[(label, (slope >= 5) & (np.mod(aspect + 45, 360) // 90 == code))
                  for code, label in enumerate(("北", "东", "南", "西"))], ("地形缺测", ~np.isfinite(slope))],
        "相对坡位": [("邻域相对低位 <−5 m", position < -5),
                 ("邻域相对中位", np.abs(position) <= 5), ("邻域相对高位 >5 m", position > 5),
                 ("地形缺测", ~np.isfinite(position))],
        "2021 地类背景": [(label, archive.worldcover == code) for code, label in WORLD_COVER.items()],
    }
    layers["2018 土样调查坐标包络"] = archive.substrate
    incidence = archive.illumination.get(SUMMER[1])
    if incidence is not None:
        layers["评估期照明"] = [("弱或背光（cos i <0.35）", incidence < .35),
                           ("中等照明（0.35–0.65）", (incidence >= .35) & (incidence < .65)),
                           ("强照明（≥0.65）", incidence >= .65), ("地形缺测", ~np.isfinite(incidence))]
    output = []
    for layer, options in layers.items():
        for label, mask in options:
            selected = mask & scope
            if selected.any():
                item = {"dimension": layer, "label": label, "scope_ha": archive.area(selected),
                        "snap": change_summary(archive, *primary["snap"], selected)}
                if "terrain_ndvi" in primary:
                    item["topographic_difference"] = agreement(archive, selected, primary["terrain_ndvi"],
                                                               primary["ndvi"])
                output.append(item)
    return output


def class_agreement(matrix, labels):
    result = []
    for index, label in enumerate(labels):
        true = matrix[index][index]
        by_map = sum(matrix[index])
        by_ref = sum(row[index] for row in matrix)
        result.append({"label": label, "precision": rounded(true / by_map) if by_map else None,
                       "recall": rounded(true / by_ref) if by_ref else None})
    return result


def landsat_comparison(archive, geometry):
    """Compare annual, 30 m modeled classes against 10 m FVC aggregated to the native CLCD grid."""
    if set(archive.landsat) != {2021, 2025}:
        return None
    items = []
    for day in SUMMER:
        with rasterio.open(archive.landsat[int(day[:4])]) as source:
            geometry_native = transform_geom("EPSG:4326", source.crs, geometry)
            mask = geometry_mask([geometry_native], out_shape=source.shape, transform=source.transform, invert=True)
            category = source.read(1, masked=True).filled(0)
            sentinel = archive.values[day]["snap"]
            fvc30 = np.full(source.shape, np.nan, dtype="float32")
            coverage = np.zeros(source.shape, dtype="float32")
            kwargs = {"src_transform": archive.profile["transform"], "src_crs": archive.profile["crs"],
                      "dst_transform": source.transform, "dst_crs": source.crs,
                      "resampling": Resampling.average}
            reproject(sentinel, fvc30, src_nodata=np.nan, dst_nodata=np.nan, **kwargs)
            reproject(np.isfinite(sentinel).astype("float32"), coverage, **kwargs)
            usable = mask & (coverage >= .80) & np.isfinite(fvc30)
            matches = usable & np.isin(category, [2, 3, 4, 7, 8])
            ref = np.isin(category[matches], [2, 3, 4])
            predicted = fvc30[matches] >= CLASS_COVER_PCT
            matrix = [[int(((predicted == pred) & (ref == label)).sum()) for label in (False, True)]
                      for pred in (False, True)]
            items.append({"year": int(day[:4]), "sentinel_date": day, "scope_pixels": int(mask.sum()),
                          "comparable_pixels": int(matches.sum()), "matrix": matrix,
                          "class_agreement": class_agreement(matrix, ["低绿量／裸地建成", "较高绿量／林灌草"]),
                          "class_counts": {label: int((mask & (category == key)).sum())
                                           for key, label in CLCD.items()}})
    return items


def summarise_pair(archive, scope, pair_id, methods=None):
    _, label, before, after, required = archive.pair_spec(pair_id)
    methods = archive.pairs(pair_id) if methods is None else methods
    by_method = {method: change_summary(archive, *data, scope) for method, data in methods.items()}
    snap = by_method["snap"]
    differences = {"snap_vs_ndvi": agreement(archive, scope, methods["snap"], methods["ndvi"])}
    terrain_method = methods.get("terrain_ndvi")
    if terrain_method:
        differences["terrain_vs_ndvi"] = agreement(archive, scope, terrain_method, methods["ndvi"])
        differences["terrain_vs_snap"] = agreement(archive, scope, terrain_method, methods["snap"])
    return {"id": pair_id, "label": label, "before_dates": list(before), "after_dates": list(after),
            "footprint_dates": list(required), "common_ha": snap["common_ha"],
            "after_summary": cover_summary(archive, methods["snap"][1], scope) if len(after)>1 else None,
            "common_fraction_of_scope": rounded(snap["common_ha"] / archive.area(scope))
            if scope.any() else None, "missing_ha": snap["missing_ha"], "methods": by_method,
            "method_difference": differences}


def scene_result(archive, day, scope, layers, quality):
    return {"date": day, "scene_id": archive.scenes[day]["scene_id"],
            "methods": {method: cover_summary(archive, values, scope) for method, values in layers.items()},
            "quality_ha": {name: archive.area(scope & (quality == value)) for name, value in QUALITY.items()},
            "outside_source_ha": archive.area(scope & (~np.isfinite(quality) | (quality == 255)))}


def zone_result(archive, feature, scope_data=None, observations=None, comparisons=None):
    props = feature["properties"]
    geom = props.get("analysis_geometry")
    base = {"id": props["id"], "name": props["name"], "scope_type": props.get("scope_type", "设计参考核心"),
            "zone_id": props.get("zone_id", props["id"]), "geometry_stage": props.get("geometry_stage"),
            "source_id": props.get("source_id"),
            "geometry": geom}
    if not geom:
        return {**base, "scope_ha": None, "status": "仅定位", "observations": [], "comparisons": [],
                "strata": [], "persistence": None}
    scope, geom_ha = scope_data if scope_data is not None else archive.mask(geom)
    projected = transform_geom("EPSG:4326", archive.profile["crs"], geom)
    in_bounds_ha = bbox_intersection_area_ha(projected, archive.bounds)
    if observations is None:
        observations = [scene_result(archive, day, scope, *archive.scene_arrays(day)) for day in archive.scenes]
    if comparisons is None:
        comparisons = [summarise_pair(archive, scope, pair_id) for pair_id in archive.pair_options]
    return {**base, "status": "可测" if scope.any() else "无像元中心落入有效归档网格",
            "scope_ha": archive.area(scope), "projected_geometry_ha": rounded(geom_ha),
            "inside_archive_geometry_ha": in_bounds_ha,
            "outside_archive_geometry_ha": rounded(max(0, geom_ha - in_bounds_ha)) if in_bounds_ha is not None else None,
            "scope_pixels": int(scope.sum()),
            "observations": observations, "comparisons": comparisons,
            "persistence": persistence(archive, scope), "phenology": temporal(archive, scope),
            "strata": strata(archive, scope, archive.pairs(DEFAULT_PAIR)),
            "cross_sensor_clcd": landsat_comparison(archive, geom)}


def feature_for(app, data, params):
    unit = params.get("unit_id")
    zone_id = params.get("zone_id")
    if unit:
        from field_observation import handle_get as field_get
        items = field_get(app, "summary", {})["units"]
        record = next((item for item in items if item.get("id", item.get("unit_id")) == unit), None)
        if not record:
            raise ValueError("未找到所选监测边界")
        if zone_id and record["zone_id"] != zone_id:
            raise ValueError("请选择与监测边界对应的参考分区")
        return {"properties": {"id": unit, "zone_id": record["zone_id"], "name": record["name"],
                               "scope_type": "监测边界", "geometry_stage": record.get("geometry_stage"),
                               "source_id": record.get("source_id"),
                               "analysis_geometry": record.get("geometry")}}
    if zone_id:
        feature = next((feature for feature in data.features if feature["properties"]["id"] == zone_id), None)
        if not feature:
            raise ValueError("未找到所选设计分区")
        return feature
    raise ValueError("请选择设计分区或作业小班")


def upload_feature(body):
    geojson = body.get("geojson")
    if not isinstance(geojson, dict):
        raise ValueError("请选择 WGS84 GeoJSON 文件")
    if geojson.get("type") == "FeatureCollection":
        features = geojson.get("features")
        if not isinstance(features, list) or not 1 <= len(features) <= 25:
            raise ValueError("一次最多可计算 25 个 GeoJSON 面要素")
    elif geojson.get("type") == "Feature":
        features = [geojson]
    else:
        features = [{"geometry": geojson}]
    result = []
    for index, feature in enumerate(features, 1):
        if not isinstance(feature, dict):
            raise ValueError("GeoJSON 文件含无效要素")
        props = feature.get("properties") or {}
        if not isinstance(props, dict):
            raise ValueError("GeoJSON 属性应为对象")
        name = props.get("name", props.get("id", f"上传范围 {index}"))
        result.append({"properties": {"id": f"upload-{index}", "zone_id": body.get("zone_id"),
                                       "name": str(name)[:120], "scope_type": "上传评估边界",
                                       "geometry_stage": props.get("geometry_stage", "uploaded"),
                                       "analysis_geometry": validate_geometry(feature.get("geometry"))}})
    return result


def required_scope(archive, feature):
    geometry = feature["properties"].get("analysis_geometry")
    if not geometry:
        raise ValueError("该范围只有定位信息，须提供可分析的监测面或设计核心面")
    return archive.mask(geometry)[0]


def compare_grid(archive, feature, pair_id):
    scope = required_scope(archive, feature)
    first, last, common = archive.pairs(pair_id)["snap"]
    common = common & scope
    return scope, first, last, common, codes_for(last - first, common)


def map_grid(archive, feature, pair_id):
    scope, first, last, common, classes = compare_grid(archive, feature, pair_id)
    rows, cols = np.where(scope)
    if not rows.size:
        return {"width": 0, "height": 0}
    r0, r1 = int(rows.min()), int(rows.max()) + 1
    c0, c1 = int(cols.min()), int(cols.max()) + 1
    grid = archive.profile["transform"]
    corners_x, corners_y = zip(*(grid @ point for point in ((c0, r0), (c1, r0), (c1, r1), (c0, r1))))
    lng, lat = transform(archive.profile["crs"], "EPSG:4326", list(corners_x), list(corners_y))
    window = (slice(r0, r1), slice(c0, c1))

    def encode(layer):
        return b64encode(layer[window].astype("uint8").tobytes()).decode("ascii")

    return {"width": c1 - c0, "height": r1 - r0, "crs": str(archive.profile["crs"]),
            "corners_wgs84": [list(point) for point in zip(lng, lat)], "pair_id": pair_id,
            "method": "snap", "units": {"before": "%", "after": "%"},
            "layers": {"before": encode(np.where(common, np.rint(first), np.where(scope, 254, 255))),
                       "after": encode(np.where(common, np.rint(last), np.where(scope, 254, 255))),
                       "change": encode(np.where(scope, classes, 255))}}


def bounded_int(input_value, minimum, maximum, label):
    try:
        value = int(input_value)
    except (ValueError, TypeError):
        raise ValueError(f"{label}须为整数") from None
    if isinstance(input_value, bool) or not minimum <= value <= maximum:
        raise ValueError(f"{label}须在 {minimum}–{maximum} 之间")
    return value


def field_dates(archive, pair_id):
    _, _, before, after, _ = archive.pair_spec(pair_id)
    if len(before) != 1 or len(after) != 1:
        raise ValueError("双期独立核验须选择前后各一景的日期对")
    return before[0], after[0]


def field_plan(archive, feature, per_stratum, seed, pair_id=DEFAULT_PAIR):
    before_date, after_date = field_dates(archive, pair_id)
    scope, _, _, _, classes = compare_grid(archive, feature, pair_id)
    sample = []
    allocation = []
    rng = np.random.default_rng(seed)
    for code, name in CHANGE_CLASSES.items():
        cells = np.flatnonzero(classes == code)
        count = min(len(cells), per_stratum)
        allocation.append({"stratum": name, "population": len(cells), "sample_n": count,
                           "area_ha": rounded(len(cells) * archive.pixel_ha),
                           "inclusion_probability": count / len(cells) if cells.size else None})
        if not count:
            continue
        positions = np.sort(rng.choice(cells, count, replace=False))
        rows, cols = np.unravel_index(positions, scope.shape)
        x, y = xy(archive.profile["transform"], rows, cols)
        lng, lat = transform(archive.profile["crs"], "EPSG:4326", x.tolist(), y.tolist())
        for row, col, lon, latitude in zip(rows, cols, lng, lat):
            sample.append({"sample_id": f"r{row}-c{col}", "longitude": round(lon, 10),
                           "latitude": round(latitude, 10), "stratum": name,
                           "inclusion_probability": count / len(cells), "before_date": before_date,
                           "after_date": after_date, "before_pct": "", "after_pct": "",
                           "reference_kind": "", "reference_source": ""})
    return {"zone_id": feature["properties"]["id"], "pair_id": pair_id, "seed": seed,
            "per_stratum": per_stratum, "pixel_support_m": 10, "population_ha": archive.area(classes > 0),
            "unobserved_ha": archive.area(scope & (classes == 0)), "allocation": allocation, "rows": sample}


def csv_samples(value):
    if not isinstance(value, str) or not value or len(value) > 1_000_000:
        raise ValueError("请导入不超过 1 MB 的 UTF-8 样本 CSV")
    rows = list(csv.DictReader(io.StringIO(value.lstrip("\ufeff"))))
    if not 1 <= len(rows) <= 5000:
        raise ValueError("样本 CSV 需包含 1–5000 条记录")
    return rows


def sample_pixel(archive, row):
    lon, lat = float(row["longitude"]), float(row["latitude"])
    if not(-180 <= lon <= 180 and -85 <= lat <= 85):
        raise ValueError("坐标应为有效 WGS84 经纬度")
    x, y = transform("EPSG:4326", archive.profile["crs"], [lon], [lat])
    i, j = rowcol(archive.profile["transform"], x[0], y[0])
    if not (0 <= i < archive.shape[0] and 0 <= j < archive.shape[1]):
        raise ValueError("样本超出原生影像范围")
    return int(i), int(j)


def match_reference_day(data, reference, allowed=None):
    target = date.fromisoformat(reference)
    candidates = sorted((abs((date.fromisoformat(day) - target).days), day)
                        for day in (allowed or data.scenes))
    if not candidates or candidates[0][0] > MIN_MATCH_DAYS:
        raise ValueError("参考样本日期与卫星相差超过 3 日")
    if allowed is None and len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        raise ValueError("参考样本日期无法唯一匹配卫星过境")
    return candidates[0][1]


def percent(value):
    result = float(value)
    if not 0 <= result <= 100:
        raise ValueError("盖度须为 0–100 的数值")
    return result


def regression_metrics(pairs):
    errors = np.asarray([result[0] for result in pairs], dtype=float)
    n = len(pairs)
    groups = {}
    for error, block in pairs:
        groups.setdefault(block, []).append(error)
    info = {"n": n, "n_spatial_blocks": len(groups),
            "bias_pp": rounded(errors.mean()) if n else None,
            "mae_pp": rounded(np.abs(errors).mean()) if n else None,
            "rmse_pp": rounded(np.sqrt(np.square(errors).mean())) if n else None,
            "interval95_pp": None}
    if len(groups) >= 5:
        summary = np.array([[len(g), sum(g), np.abs(g).sum(), np.square(g).sum()] for g in groups.values()])
        rng = np.random.default_rng(3101)
        draws = summary[rng.integers(0, len(summary), (600, len(summary)))].sum(axis=1)
        draws = draws[:, 1:] / draws[:, :1]
        draws[:, 2] = np.sqrt(draws[:, 2])
        limits = np.percentile(draws, (2.5, 97.5), axis=0).T
        info["interval95_pp"] = {key: [rounded(x) for x in values] for key, values in
                                 zip(("bias", "mae", "rmse"), limits)}
    return info


def class_count_interval(population, sample, hits, tail):
    """Invert the finite-population hypergeometric tails for a confidence interval."""
    from scipy.stats import hypergeom

    if population == sample:
        return hits, hits
    low, high = hits, population - sample + hits
    while low < high:
        middle = (low + high) // 2
        if hypergeom.sf(hits - 1, population, middle, sample) >= tail:
            high = middle
        else:
            low = middle + 1
    lower = low
    low, high = hits, population - sample + hits
    while low < high:
        middle = (low + high + 1) // 2
        if hypergeom.cdf(hits, population, middle, sample) >= tail:
            low = middle
        else:
            high = middle - 1
    return lower, low


def design_adjusted_area(classes, truth_by_stratum, plan, pixel_ha):
    """Use the stratified confusion proportions to estimate observed-area class totals."""
    total = int((classes > 0).sum())
    if not total or not plan:
        return None
    mapped_areas = {code: item["population"] for code, item in zip(CHANGE_CLASSES, plan["allocation"])}
    if any(pop > 0 and len(truth_by_stratum[code]) != min(pop, plan["per_stratum"])
           for code, pop in mapped_areas.items()):
        return None
    matrix_area, intervals = [], []
    estimates = []
    tail = .05 / (2 * sum(pop > 0 for pop in mapped_areas.values()))
    for mapped_code, pop in mapped_areas.items():
        labels = truth_by_stratum[mapped_code]
        area_row, limits = [], []
        for code in CHANGE_CLASSES:
            hits = np.asarray(labels) == code
            n = len(hits)
            area_row.append(pop * hits.mean() * pixel_ha if n else 0.0)
            limits.append(class_count_interval(pop, n, int(hits.sum()), tail))
        matrix_area.append(area_row)
        intervals.append(limits)
    bounds = np.asarray(intervals).sum(axis=0) * pixel_ha
    total_ha = total * pixel_ha
    for index, (code, name) in enumerate(CHANGE_CLASSES.items()):
        area = sum(row[index] for row in matrix_area)
        estimates.append({"class": name, "mapped_ha": rounded(mapped_areas[code] * pixel_ha),
                          "adjusted_ha": rounded(area), "interval95_ha": [
                              rounded(bounds[index, 0]), rounded(bounds[index, 1])]})
    return {"area": estimates, "area_weighted_accuracy": class_agreement(matrix_area, list(CHANGE_CLASSES.values())),
            "frame_ha": rounded(total_ha), "unobserved_ha": plan["unobserved_ha"],
            "method": "分层简单随机抽样；误分类改正面积；有限总体超几何区间按各抽样层联合调整"}


def validate_samples(archive, feature, rows, plan=None, pair_id=DEFAULT_PAIR):
    dates = field_dates(archive, pair_id)
    scope, _, _, _, classes = compare_grid(archive, feature, pair_id)
    matching_plan = {row["sample_id"]: row for row in plan["rows"]} if plan else {}
    statistics = {method: {"全部": []} for method in METHODS}
    method_pairs = {key: {method: [] for method in methods} for key, methods in (
        ("snap_vs_ndvi", ("snap", "ndvi")), ("ndvi_vs_terrain", ("ndvi", "terrain_ndvi")))}
    included, excluded = [], []
    seen = set()
    seen_points = set()
    truth_by_stratum = {code: [] for code in CHANGE_CLASSES}
    matrix = [[0] * 3 for _ in CHANGE_CLASSES]
    for index, row in enumerate(rows, 2):
        sample_id = str(row.get("sample_id") or index)[:120]
        try:
            kind = (row.get("reference_kind") or "").strip()
            source = (row.get("reference_source") or "").strip()
            if kind not in ("field", "orthophoto") or not source:
                raise ValueError("请注明 field 或 orthophoto，以及独立参考来源")
            i, j = sample_pixel(archive, row)
            if not scope[i, j]:
                raise ValueError("样本不在当前评估地块的 10 m 像元范围")
            expected_id = f"r{i}-c{j}"
            if plan and (sample_id != expected_id or sample_id not in matching_plan):
                raise ValueError("样点与该次抽样计划不匹配")
            if sample_id in seen:
                raise ValueError("样本 ID 重复")
            if row.get("before_pct") or row.get("after_pct"):
                direct_dates = [row["before_date"], row["after_date"]]
                matched_dates = [match_reference_day(archive, value, (day,))
                                 for value, day in zip(direct_dates, dates)]
                if date.fromisoformat(direct_dates[0]) >= date.fromisoformat(direct_dates[1]):
                    raise ValueError("后期参考日期须晚于前期")
                references = [percent(row["before_pct"]), percent(row["after_pct"])]
            else:
                direct_dates = [row["date"]]
                matched_dates = [match_reference_day(archive, row["date"])]
                references = [percent(row["cover_pct"])]
                if plan:
                    raise ValueError("分层面积估计需要每个抽中位置两期参考盖度")
            if any((i, j, day) in seen_points for day in matched_dates):
                raise ValueError("同一像元和过境已纳入参考样本")
            if not any(np.isfinite(archive.scene_arrays(day)[0]["snap"][i, j]) for day in matched_dates):
                raise ValueError("匹配位置的 SNAP 像元缺测")
            seen.add(sample_id)
            seen_points.update((i, j, day) for day in matched_dates)
            worldcover = archive.worldcover[i, j]
            slope = archive.terrain["slope"][i, j]
            group = WORLD_COVER.get(int(worldcover), "地类未知") if np.isfinite(worldcover) else "地类未知"
            field_group = (row.get("stratum") or "").strip()[:60] if not plan else ""
            topo_group = "坡度未知" if not np.isfinite(slope) else "缓坡" if slope < 10 else "中坡" if slope < 25 else "陡坡"
            compare = {}
            for day, reference in zip(matched_dates, references):
                compare[day] = {}
                for method in METHODS:
                    layer = archive.scene_arrays(day)[0].get(method)
                    if layer is None or not np.isfinite(layer[i, j]):
                        continue
                    estimated = float(layer[i, j])
                    error = (estimated - reference, (i // 10, j // 10))
                    groups = statistics[method]
                    for label in ("全部", f"WorldCover · {group}", f"坡度 · {topo_group}"):
                        groups.setdefault(label, []).append(error)
                    if field_group:
                        groups.setdefault(f"野外底材 · {field_group}", []).append(error)
                    compare[day][method] = {"estimate_pct": rounded(estimated), "error_pp": rounded(error[0])}
                for statistics_pair in method_pairs.values():
                    if all(method in compare[day] for method in statistics_pair):
                        for method, errors in statistics_pair.items():
                            errors.append((compare[day][method]["error_pp"], (i // 10, j // 10)))
            mapped = int(classes[i, j])
            truth = codes_for(references[1] - references[0], True) if len(references) == 2 else None
            if truth and mapped:
                matrix[mapped - 1][truth - 1] += 1
                truth_by_stratum[mapped].append(truth)
            included.append({"sample_id": sample_id, "reference_kind": kind, "reference_source": source,
                             "sentinel_dates": matched_dates, "reference_dates": direct_dates,
                             "reference_pct": references, "estimates": compare, "worldcover": group,
                             "slope": topo_group, "map_class": CHANGE_CLASSES.get(mapped),
                             "reference_class": CHANGE_CLASSES.get(truth)})
        except (KeyError, ValueError, TypeError, rasterio.errors.RasterioError) as error:
            excluded.append({"row": index, "sample_id": sample_id, "reason": str(error)})
    return {"status": "有用户提供的独立参考配对" if included else "无有效独立配对",
            "included": included, "excluded": excluded, "matched_samples": len(included),
            "cover_errors": {method: [{"stratum": label, **regression_metrics(pairs)}
                                      for label, pairs in groups.items()] for method, groups in statistics.items()},
            "matched_method_errors": {comparison: {method: regression_metrics(pairs)
                                                   for method, pairs in groups.items()}
                                      for comparison, groups in method_pairs.items()},
            "change_counts": matrix, "change_accuracy": class_agreement(matrix, list(CHANGE_CLASSES.values())),
            "change_area_estimate": design_adjusted_area(classes, truth_by_stratum, plan, archive.pixel_ha),
            "interval_method": "100 m 空间块自举 95% 区间，至少五个独立网格块；描述本次样本误差"}


def reference_info(archive):
    return {"status": "待导入同期独立参考", "independent_pairs": 0,
            "sample_kinds": ["field", "orthophoto"], "max_date_difference_days": MIN_MATCH_DAYS,
            "cross_sensor_clcd": set(archive.landsat) == {2021, 2025}, **archive.provenance}


def scope_key(feature):
    properties = feature["properties"]
    scope_type = properties.get("scope_type", "设计参考核心")
    # The stored scope digest predates the monitoring-boundary name.
    persisted_type = "工程作业小班" if scope_type == "监测边界" else scope_type
    key = {"geometry": properties["analysis_geometry"], "scope_type": persisted_type,
           "zone_id": properties.get("zone_id", properties["id"])}
    if properties.get("scope_type") != "上传评估边界":
        key["scope_id"] = properties["id"]
    return hashlib.sha256(json.dumps(key, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def validation_history(app, feature=None, full=False):
    if not hasattr(app, "db"):
        return []
    with app.db() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_cover_validation'").fetchone()
        if not exists:
            return []
        if feature:
            rows = db.execute("SELECT body FROM remote_cover_validation WHERE scope_key=? ORDER BY created DESC LIMIT 20",
                              (scope_key(feature),)).fetchall()
        else:
            rows = db.execute("SELECT body FROM remote_cover_validation ORDER BY created DESC LIMIT 100").fetchall()
    history = [json.loads(row[0]) for row in rows]
    for item in history:
        if item.get("scope_type") == "工程作业小班":
            item["scope_type"] = "监测边界"
    if full:
        return history
    return [{k: item[k] for k in ("id", "created", "scope_id", "zone_id", "scope_name", "pair_id", "comparison_dates",
                                 "matched_dates", "matched_samples", "cover_errors", "matched_method_errors",
                                 "change_area_estimate")}
            for item in history]


def save_validation(app, feature, result, plan, pair_id, dates):
    props = feature["properties"]
    record = {"id": uuid.uuid4().hex[:16], "created": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
              "scope_id": props["id"], "zone_id": props.get("zone_id", props["id"]), "scope_name": props["name"],
              "scope_type": props.get("scope_type", "设计参考核心"), "pair_id": pair_id,
              "comparison_dates": dates,
              "matched_dates": sorted({day for item in result["included"] for day in item["sentinel_dates"]}),
              "sampling_plan": {k: plan[k] for k in ("seed", "per_stratum", "allocation")} if plan else None,
              **result}
    if result["matched_samples"] and hasattr(app, "db"):
        with app.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS remote_cover_validation
                          (id TEXT PRIMARY KEY, scope_key TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS remote_cover_validation_scope ON remote_cover_validation(scope_key, created)")
            db.execute("INSERT INTO remote_cover_validation VALUES(?,?,?,?)",
                       (record["id"], scope_key(feature), record["created"], json.dumps(record, ensure_ascii=False)))
        record["saved"] = True
    return record


def summary(archive, features):
    scopes = {feature["properties"]["id"]: archive.mask(geometry) for feature in features
              if (geometry := feature["properties"].get("analysis_geometry"))}
    observations = {key: [] for key in scopes}
    comparisons = {key: [] for key in scopes}
    if scopes:
        for day in archive.scenes:
            layers, quality = archive.scene_arrays(day)
            for key, (mask, _) in scopes.items():
                observations[key].append(scene_result(archive, day, mask, layers, quality))
        for pair_id in archive.pair_options:
            methods = archive.pairs(pair_id)
            for key, (mask, _) in scopes.items():
                comparisons[key].append(summarise_pair(archive, mask, pair_id, methods))
    zones = [zone_result(archive, feature, scopes.get(feature["properties"]["id"]),
                         observations.get(feature["properties"]["id"]),
                         comparisons.get(feature["properties"]["id"])) for feature in features]
    return {"version": VERSION, "default_pair_id": archive.default_pair_id, "methods": METHODS, "coverage":archive.campaign,
            "scenes": list(archive.scenes.values()), "zones": zones,
            "thresholds": {"change_pp": CHANGE_PP, "low_cover_pct": LOW_COVER_PCT,
                           "histogram_cutpoints_pct": [0, 10, 30, 50, 70, 90, 100],
                           "clcd_check_threshold_pct": CLASS_COVER_PCT},
            "grid": {"crs": str(archive.profile["crs"]), "pixel_m": 10, "pixel_ha": archive.pixel_ha,
                     "scope": "UTM 水平投影，按落在范围内的像元中心计数",
                     "terrain_support_m": int(archive.terrain["spacing"])},
            "reference": reference_info(archive)}


def with_history(app, result):
    zones = []
    from local_monitoring import catalogue, context
    samples = catalogue(app.root)
    for zone in result["zones"]:
        local = samples and samples["zones"].get(zone["id"])
        if local and not zone["geometry"]:
            zone = {**zone, "status":"局部观测", "local":{**local, "basis": context(local)}}
        history = []
        if zone["geometry"]:
            history = validation_history(app, {"properties": {**zone, "analysis_geometry": zone["geometry"]}})
        zones.append({**zone, "validation": history[0] if history else None})
    matched = sum(zone["validation"]["matched_samples"] for zone in zones if zone["validation"])
    return {**result, "zones": zones, "reference": {**result["reference"],
                                                    "saved_matched_samples": matched}}


def index_inventory(root):
    return sorted(path.stem for path in (root / "data" / "remote23" / "extra").glob("*.json")
                  if path.with_suffix(".tif").is_file())


@lru_cache(maxsize=2)
def read_compiled(path, modified_ns):
    return read_json(path)


def compiled_summary(root):
    path = root / "data" / "remote23" / "summary.json"
    if not path.is_file():
        return None
    result = read_compiled(path, path.stat().st_mtime_ns)
    assessment = root / "data/coverage/assessment.json"
    if assessment.exists() and (not result.get("coverage") or
                                result["coverage"]!=read_compiled(assessment,assessment.stat().st_mtime_ns)):
        return None
    if result["version"] == VERSION and result.get("included_extra") == index_inventory(root):
        return result
    return None


def compile_summary(root):
    inventory = index_inventory(root)
    data = Archive(root)
    result = summary(data, data.features)
    result["included_extra"] = inventory
    path = root / "data" / "remote23" / "summary.json"
    tmp = path.with_suffix(".part.json")
    tmp.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    tmp.replace(path)
    return path


def handle_get(app, action, params):
    root = Path(app.root).resolve()
    if action == "local_samples.json":
        from local_monitoring import catalogue, context
        samples = catalogue(root)
        if not samples:
            return {"zones":{}}
        return {**samples, "zones":{k:{**s,"basis":context(s)} for k,s in samples["zones"].items()}}
    if action in {"passes.csv","passes.json","catalogue.json","assessment.json"} or action in {
            f"summer_{year}.tif" for year in range(2018,2027)}:
        from assessment_report import ReportDocument
        types = {"csv":"text/csv; charset=utf-8","tif":"image/tiff","json":"application/json; charset=utf-8"}
        return ReportDocument((root/"data/coverage"/action).read_bytes(),types[action.rsplit(".",1)[1]])
    if action == "phenology" or action.startswith("phenology/"):
        from phenology23 import handle_get as read_phenology
        return read_phenology(root, action, params)
    if action in ("", "summary") and not params.get("unit_id"):
        precomputed = compiled_summary(root)
        if precomputed:
            if params.get("zone_id"):
                zones = [zone for zone in precomputed["zones"] if zone["id"] == params["zone_id"]]
                if not zones:
                    raise ValueError("未找到所选设计分区")
                precomputed = {**precomputed, "zones": zones}
            return with_history(app, precomputed)
    if action == "validation" and not (params.get("zone_id") or params.get("unit_id")):
        return {"runs": validation_history(app)}
    data = archive(str(root), tuple(index_inventory(root)))
    if action in ("", "summary"):
        features = (feature_for(app, data, params),) if params.get("zone_id") or params.get("unit_id") else data.features
        return with_history(app, summary(data, features))
    if action == "comparison":
        feature = feature_for(app, data, params)
        return summarise_pair(data, required_scope(data, feature), params.get("pair_id") or DEFAULT_PAIR)
    if action == "validation":
        feature = feature_for(app, data, params) if params.get("zone_id") or params.get("unit_id") else None
        return {"runs": validation_history(app, feature, full=bool(feature))}
    if action == "map":
        return map_grid(data, feature_for(app, data, params), params.get("pair_id") or DEFAULT_PAIR)
    if action == "sampling":
        n = bounded_int(params.get("per_stratum", 24), 2, 200, "每层抽取数")
        seed = bounded_int(params.get("seed", 20261208), 0, 2**32 - 1, "随机种子")
        return field_plan(data, feature_for(app, data, params), n, seed, params.get("pair_id") or DEFAULT_PAIR)
    raise ValueError("未知遥感专业评估入口")


def handle_post(app, action, body):
    root = Path(app.root).resolve()
    data = archive(str(root), tuple(index_inventory(root)))
    if action == "analyze":
        return with_history(app, summary(data, upload_feature(body)))
    if action in ("map", "sampling", "validate", "validation", "comparison"):
        features = upload_feature(body) if body.get("geojson") else (feature_for(app, data, body),)
        feature_index = bounded_int(body.get("feature_index", 0), 0, len(features) - 1, "要素序号")
        feature = features[feature_index]
        if action == "map":
            return map_grid(data, feature, body.get("pair_id") or DEFAULT_PAIR)
        if action == "comparison":
            return summarise_pair(data, required_scope(data, feature), body.get("pair_id") or DEFAULT_PAIR)
        if action == "validation":
            return {"runs": validation_history(app, feature, full=True)}
        n = bounded_int(body.get("per_stratum", 24), 2, 200, "每层抽取数")
        seed = bounded_int(body.get("seed", 20261208), 0, 2**32 - 1, "随机种子")
        pair_id = body.get("pair_id") or DEFAULT_PAIR
        if action == "sampling":
            return field_plan(data, feature, n, seed, pair_id)
        plan = field_plan(data, feature, n, seed, pair_id) if body.get("use_sampling_plan") else None
        result = validate_samples(data, feature, csv_samples(body.get("samples_csv")), plan, pair_id)
        return save_validation(app, feature, result, plan, pair_id, field_dates(data, pair_id))
    raise ValueError("未知遥感专业评估入口")


if __name__ == "__main__":
    print(compile_summary(Path(__file__).resolve().parent))
