"""Reproduce the West Pit observation and reference-agreement assessment offline."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import replace
from datetime import date
import json
import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import shapes
from rasterio.warp import reproject, transform, transform_geom
from scipy.ndimage import binary_dilation, distance_transform_edt
from scipy.special import softmax
from scipy.stats import rankdata, spearmanr

from greening_pixels import (
    SCL_BAD, UTC_PLUS_8, WGS84, _complete_support, _divide, _grid,
    _patch_mask, _scene, _settings, _sha256, _warp,
)


ROOT = Path(__file__).resolve().parent
RELATIVE_DATA = Path("data/xilutian21")
LAND_THRESHOLD = .80
PAIR_DAYS = 15
BLOCK_METRES = 400
VALIDATION_BUFFER_METRES = 80
CHANGE_BLOCK_METRES = 100
MIN_BOOTSTRAP_BLOCKS = 5
BRIGHTNESS_DARK = .16  # Unitless red + NIR reflectance, a spectral subset of reference background.
MIN_CLASS_SCORE = .60
MIN_CLASS_MARGIN = .15
CLASSES = {1: "background", 2: "low", 3: "tree"}
WC_GROUPS = {1: (50, 60), 2: (20, 30), 3: (10,)}
WC_LABELS = {10: "树木", 20: "灌木", 30: "草地", 40: "耕地", 50: "建成",
             60: "裸地或稀疏植被", 70: "冰雪", 80: "水面", 90: "草本湿地",
             95: "红树林", 100: "苔藓与地衣"}
METRICS = ("ndvi", "msavi2", "nirv", "ndre", "bsi")
SEASONS = {"spring": ((4, 1), (5, 31)), "summer": ((7, 1), (8, 31)),
           "autumn": ((9, 20), (10, 31))}
CONCORDANCE = {"msavi2": .05, "nirv": .025, "ndre_opposing": .025, "min_patch_ha": .12}
CALIBRATION, BASELINE_THRESHOLDS = _settings({}, None)
REFERENCES = {
    "msavi2": "https://doi.org/10.1016/0034-4257(94)90134-1",
    "nirv": "https://doi.org/10.1126/sciadv.1602244",
    "ndre": "https://doi.org/10.1155/2024/6668228",
    "bsi": "https://algorithm-catalogue.dev.apex.esa.int/apps/bsi",
    "spatial_blocks": "https://doi.org/10.1111/ecog.02881",
    "worldcover": "https://doi.org/10.5281/zenodo.7254221",
    "worldcover_validation": "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/docs/WorldCover_PVR_V2.0.pdf",
    "canopy_structure": "https://ai.meta.com/ai-for-good/datasets/canopy-height-maps/",
}


def stamp(scene):
    return scene.time.isoformat().replace("+00:00", "Z")


def season(scene):
    month_day = (scene.time.month, scene.time.day)
    return next((name for name, (start, end) in SEASONS.items() if start <= month_day <= end), None)


def campaign_inputs(root, index):
    """Reuse band headers validated by the publication job. Retain published period IDs."""
    from greening_pixels import Band, Scene, _band_name, _utc
    from rasterio.transform import Affine
    lookup = root/"data/coverage/historical_scene_ids.json"
    aliases = json.loads(lookup.read_text(encoding="utf8")) if lookup.exists() else {}
    result = []
    for row in json.loads(index.read_text(encoding="utf8")):
        name = row["scene_id"]
        if Path(name).name != name or not name.startswith("S2"):
            raise ValueError("无效过境编号")
        path = root/"data/imported"/name/"scene.json"
        meta = json.loads(path.read_text(encoding="utf8"))
        if meta["scene_id"] != name or meta["acquired_utc"] != row["acquired_at"]:
            raise ValueError("过境时间与影像目录不匹配")
        bands = {}
        for key, info in meta["bands"].items():
            label = _band_name(key, "sentinel2", "S30")
            if label is None:
                continue
            if info["file"] != key+".tif" or not key.isalnum():
                raise ValueError("无效波段路径")
            bands[label] = Band(path.parent/info["file"],1,label,
                 1 if label=="scl" else float(info["scale"]),0 if label=="scl" else float(info["offset"]),
                 info["nodata"],float(info["native_pixel_m"]),rasterio.crs.CRS.from_string(info["crs"]),
                 Affine(*info["transform"][:6]),(info["height"],info["width"]),info["sha256"],info["href"])
        # Review URLs historically used the first crop ID. The manifest and
        # item_id still identify the actual edition used for the new metrics.
        identifier = aliases.get(name[:3]+"_"+row["acquired_at"][:10],name)
        scene = Scene(identifier,meta["item_id"],_utc(row["acquired_at"]),"s2","sentinel2",meta["platform"],
                      meta.get("overpass_key"),meta["tile"],meta["asset_item_id"],meta["bbox_wgs84"],
                      bands,meta["crop_sha256"],False)
        result.append((scene,path))
    return sorted(result,key=lambda item:item[0].time)


def image_inputs(root, data):
    """Pick one original Sentinel-2 crop per overpass, preferring the expanded import."""
    index = root/"data/coverage/optical_index.json"
    if index.is_file():
        return campaign_inputs(root,index)
    paths = [
        *sorted((data / "imagery/data/imported").glob("*/scene.json")),
        # Period and field review IDs include the crop ID. Keep the first published
        # crop of an acquisition when a subsequent import expands its extent.
        *sorted((root / "data/imported").glob("S2*/scene.json"),
                key=lambda p: (json.loads(p.read_text(encoding="utf8")).get("downloaded_utc", ""), p.name, str(p))),
        *sorted((root / "data/raw/crops").glob("S2*.tif")),
    ]
    selected = []
    for path in paths:
        scene = _scene(root, path)
        if scene.family != "sentinel2":
            continue
        if any(scene.tile == old.tile and scene.platform.lower().replace("sentinel-2", "s2") ==
               old.platform.lower().replace("sentinel-2", "s2") and
               abs((scene.time - old.time).total_seconds()) <= 180 for old, _ in selected):
            continue
        selected.append((scene, path))
    if not selected:
        raise ValueError("未找到本地 Sentinel-2 影像")
    return sorted(selected, key=lambda item: item[0].time)


def grid_window(inside, outside):
    col, row = (~outside.affine) @ (inside.affine.c, inside.affine.f)
    row, col = round(row), round(col)
    return np.s_[row:row + inside.shape[0], col:col + inside.shape[1]]


def observation_grids(zones, anchor):
    vertices = []
    for zone in zones:
        geometry = transform_geom(WGS84, anchor.crs, zone["geometry"])
        polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        vertices.extend(point for polygon in polygons for ring in polygon for point in ring)
    xs, ys = zip(*vertices)
    xmin, ymin, xmax, ymax = min(xs) - 300, min(ys) - 300, max(xs) + 300, max(ys) + 300
    projected = {"type": "Polygon", "coordinates": [[(xmin, ymin), (xmax, ymin), (xmax, ymax),
                                                        (xmin, ymax), (xmin, ymin)]]}
    bounds = transform_geom(anchor.crs, WGS84, projected)
    grids = {}
    zones_on_grid = {}
    for resolution in (10, 20):
        template = replace(anchor, native_m=resolution)
        full = _grid(bounds, template, {})
        grids[resolution] = full
        for zone in zones:
            local = _grid(zone["geometry"], template, {})
            window = grid_window(local, full)
            area = np.zeros(full.shape)
            area[window] = local.area_ha
            # Include the inside and outside neighbouring pixels when measuring distances.
            inside = np.pad(local.center, 1)
            core = np.zeros(full.shape, dtype=bool)
            core[window] = distance_transform_edt(inside)[1:-1, 1:-1] * resolution > 20
            zones_on_grid[zone["properties"]["id"], resolution] = area, core
    return grids, zones_on_grid


def vegetation_indices(red, nir, valid):
    ndvi = _divide(nir - red, nir + red, valid)
    # Guard the radicand when a valid product contains a small negative BOA value.
    radicand = (2 * nir + 1) ** 2 - 8 * (nir - red)
    msavi2 = np.where(valid & (radicand >= 0), (2 * nir + 1 - np.sqrt(np.maximum(radicand, 0))) / 2, np.nan)
    return {"ndvi": ndvi, "msavi2": msavi2, "nirv": nir * ndvi,
            "brightness": np.where(valid, red + nir, np.nan),
            "baseline": np.clip((ndvi - CALIBRATION["ndvi_soil"]) /
                                (CALIBRATION["ndvi_vegetation"] - CALIBRATION["ndvi_soil"]), 0, 1) * 100}


def cached_scene_arrays(scene, grids, directory=None):
    """Memory-map full extent rasters during repeat offline calculations only."""
    import os
    import hashlib
    import inspect
    directory = directory or os.getenv("MINEGREEN_GRID_CACHE")
    if not directory:
        return scene_arrays(scene, grids)
    directory=Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    signature = (inspect.getsource(scene_arrays), inspect.getsource(vegetation_indices),
                 _sha256(Path(__file__).with_name('greening_pixels.py')), scene.legacy,
                 [(n,b.sha256,b.scale,b.offset,b.nodata) for n,b in sorted(scene.bands.items())],
                 [(r,str(g.crs),list(g.affine),g.shape) for r,g in grids.items()])
    path=directory/(hashlib.sha256(repr(signature).encode()).hexdigest()+'.npy')
    if not path.exists():
        layers=scene_arrays(scene,grids)
        fields=[(str(r)+'_'+k,a.dtype,a.shape) for r,items in layers.items() for k,a in items.items()]
        if not fields:
            return {}
        temp=path.with_suffix('.'+str(os.getpid())+'.npy')
        mapped=np.lib.format.open_memmap(temp,mode='w+',dtype=np.dtype(fields),shape=(1,))
        for r,items in layers.items():
            for k,a in items.items():
                mapped[str(r)+'_'+k][0]=a
        del mapped
        temp.replace(path)
    mapped=np.load(path,mmap_mode='r',allow_pickle=False)
    result={}
    for field in mapped.dtype.names:
        resolution,name=field.split('_',1)
        result.setdefault(int(resolution),{})[name]=mapped[field][0]
    return result


def scene_arrays(scene, grids):
    """Read BOA bands on native support and a common 20 m comparison grid."""
    result = {}
    with ExitStack() as stack:
        datasets = {}

        def read(name):
            band = scene.bands[name]
            if band.path not in datasets:
                datasets[band.path] = stack.enter_context(rasterio.open(band.path))
            array = datasets[band.path].read(band.index, masked=True)
            raw = array.data
            valid = ~np.ma.getmaskarray(array) & np.isfinite(raw)
            if band.nodata is not None:
                valid &= raw != band.nodata
            return band, raw, valid

        qa_band, scl, qa_valid = read("scl")
        clear = qa_valid & np.isin(scl, (4, 5, 6)) & ~binary_dilation(np.isin(scl, SCL_BAD) | ~qa_valid)
        qa = np.where(clear, np.where(scl == 6, 2, 1), 0).astype(np.uint8)
        physical = {}
        for name in scene.bands.keys() & {"red", "nir", "green", "blue", "rededge", "narrow_nir", "swir"}:
            band, raw, valid = read(name)
            valid &= _warp(qa, qa_band, band, Resampling.nearest) != 0
            if scene.legacy:
                valid &= raw > 0
            physical[name] = band, np.where(valid, raw.astype(float) * band.scale + band.offset, np.nan), valid

        def reflectance(name, grid):
            band, values, valid = physical[name]
            return np.where(_complete_support(valid, band, grid),
                            _warp(values, band, grid, Resampling.average, missing=np.nan), np.nan)

        for resolution, grid in grids.items():
            if scene.primary_band.native_m > resolution + .001:
                continue
            qa_grid = _warp(qa, qa_band, grid, Resampling.nearest)
            red, nir = reflectance("red", grid), reflectance("nir", grid)
            observed = np.isfinite(red) & np.isfinite(nir) & ((red + nir) > .01)
            if scene.legacy and "green" in physical:
                observed &= np.isfinite(reflectance("green", grid))
            land, water = observed & (qa_grid == 1), observed & (qa_grid == 2)
            bands = vegetation_indices(red, nir, land)
            bands["qa"] = np.where(land, 1, np.where(water, 2, 0)).astype(np.uint8)
            if resolution == 20 and {"rededge", "narrow_nir"} <= physical.keys():
                edge, narrow = reflectance("rededge", grid), reflectance("narrow_nir", grid)
                bands["ndre"] = _divide(narrow - edge, narrow + edge, (qa_grid == 1) & (narrow + edge > .01))
            if resolution == 20 and {"blue", "swir"} <= physical.keys():
                bare, green = reflectance("swir", grid) + red, nir + reflectance("blue", grid)
                bands["bsi"] = _divide(bare - green, bare + green, land & (bare + green > .01))
            result[resolution] = {name: value.astype(np.float32) if value.dtype.kind == "f" else value
                                  for name, value in bands.items()}
    return result


def reference_layer(path, band, grid, method=Resampling.nearest, *, weights=None):
    with rasterio.open(path) as dataset:
        source = dataset.read(band, masked=True).astype(np.float32)
        values = source.filled(np.nan)
        if weights is not None:
            values = np.where(weights > 0, values * weights, 0.)
        result = np.full(grid.shape, np.nan, dtype=np.float32)
        reproject(values, result, src_transform=dataset.transform, src_crs=dataset.crs,
                  dst_transform=grid.affine, dst_crs=grid.crs, src_nodata=np.nan,
                  dst_nodata=np.nan, resampling=method)
        return result


def references_for_grid(data, grids):
    """Align categorical references by nearest neighbour, then aggregate 10 m support."""
    fine, coarse = grids[10], grids[20]
    wc_file = data / "worldcover2021.tif"
    canopy_file = data / "canopy_structure.tif"
    wc = reference_layer(wc_file, 1, fine) if wc_file.is_file() else np.full(fine.shape, np.nan)
    wc_share = {code: _warp((wc == code).astype(np.float32), fine, coarse, Resampling.average)
                for code in WC_LABELS}
    groups = np.zeros(coarse.shape, dtype=np.uint8)
    for code, members in WC_GROUPS.items():
        groups[sum(wc_share[member] for member in members) >= .75] = code
    fraction = np.full(coarse.shape, np.nan)
    height = fraction.copy()
    structure_valid = np.zeros(coarse.shape, dtype=bool)
    if canopy_file.is_file():
        with rasterio.open(canopy_file) as dataset:
            weights = dataset.read(3, masked=True).filled(0.)
        valid_support = np.nan_to_num(reference_layer(canopy_file, 3, fine), nan=0.)
        relative = _warp(valid_support, fine, coarse, Resampling.average)
        structure_valid = relative >= .8
        for index, target in [(1, height), (2, fraction)]:
            weighted = np.nan_to_num(reference_layer(canopy_file, index, fine, weights=weights), nan=0.)
            total = _warp(weighted, fine, coarse, Resampling.average)
            np.divide(total, relative, out=target, where=structure_valid)
    return {"wc10": wc, "wc20_share": wc_share, "groups": groups,
            "height": height, "tall_share": fraction, "structure_valid": structure_valid}


def rounded(value, digits=5):
    return round(float(value), digits) if math.isfinite(value) else None


def stats(values, area, resolution, scope=None):
    valid = np.isfinite(values) & (area > 0)
    if scope is not None:
        valid &= scope
    if not valid.any():
        return {"mean": None, "median": None, "p10": None, "resolution_m": resolution,
                "valid_ha": 0., "n_pixels": 0}
    data, weight = values[valid], area[valid]
    order = np.argsort(data)
    edges = np.cumsum(weight[order])
    q10, q50 = data[order[np.searchsorted(edges, edges[-1] * np.array([.1, .5]))]]
    return {"mean": rounded(np.average(data, weights=weight)), "median": rounded(q50), "p10": rounded(q10),
            "resolution_m": resolution, "valid_ha": rounded(edges[-1]), "n_pixels": int(valid.sum())}


def zone_reference(reference, area):
    total = area.sum()
    fractions = {str(code): {"label": label, "ha": rounded(np.sum(reference["wc20_share"][code] * area)),
                             "fraction": rounded(np.sum(reference["wc20_share"][code] * area) / total)}
                 for code, label in WC_LABELS.items()}
    observed = stats(reference["tall_share"], area, 20)
    return {"worldcover_2021": fractions, "groups_ha": {
        label: rounded(area[reference["groups"] == key].sum()) for key, label in CLASSES.items()},
        "tall_canopy_share": observed["mean"], "structure_valid_ha": observed["valid_ha"],
        "mean_canopy_height_m": stats(reference["height"], area, 20)["mean"]}


def observation(scene, arrays, areas, reference):
    resolution = min(arrays)
    primary = arrays[resolution]
    area, core = areas[resolution]
    land = primary["qa"] == 1
    land_ha = area[land].sum()
    water_ha = area[primary["qa"] == 2].sum()
    total = area.sum()
    valid_fraction = land_ha / total
    summaries = {}
    for name in METRICS:
        support = 20 if name in ("ndre", "bsi") else resolution
        if name in arrays[support]:
            summaries[name] = stats(arrays[support][name], areas[support][0], support)
    coarse_area = areas[20][0]
    groups = reference["groups"]
    core_stats = stats(primary["msavi2"], area, resolution, core)
    return {
        "scene_id": scene.id, "acquired_utc": stamp(scene), "date": scene.time.date().isoformat(),
        "acquired_local": scene.time.astimezone(UTC_PLUS_8).isoformat(),
        "season": season(scene), "resolution_m": resolution,
        "quality": {"status": "accepted" if valid_fraction >= LAND_THRESHOLD else "partial" if land_ha else "no_valid",
                    "land_valid_fraction": rounded(valid_fraction), "valid_ha": rounded(land_ha),
                    "water_ha": rounded(water_ha), "missing_ha": rounded(max(0, total - land_ha - water_ha)),
                    "planned_ha": rounded(total),
                    "dark_land_ha": rounded(area[land & (primary["brightness"] < BRIGHTNESS_DARK)].sum())},
        "indices": summaries,
        "baseline_2_0": {"mean_fvc_pct": stats(primary["baseline"], area, resolution)["mean"],
                         "at_50pct_ha": rounded(area[primary["baseline"] >= 50].sum()) if land_ha else None},
        "boundary_sensitivity": {"core_support_m": 20, "core_ha": rounded(area[core].sum()),
                                 "core_valid_ha": core_stats["valid_ha"], "core_msavi2": core_stats["mean"]},
        "strata": {label: {name: stats(arrays[20][name], coarse_area, 20, groups == key)
                          for name in METRICS if name in arrays[20]}
                   for key, label in CLASSES.items()},
    }


def block_indices(grid, size):
    row, col = np.indices(grid.shape)
    x = grid.affine.c + (col + .5) * grid.affine.a
    y = grid.affine.f + (row + .5) * grid.affine.e
    return np.floor(x / size).astype(int), np.floor(y / size).astype(int), x, y


def spatial_holdouts(grid, usable, inference=None):
    """Each labelled cell is evaluated once, with an 80 m gap to the training set."""
    all_bx, all_by, all_x, all_y = block_indices(grid, BLOCK_METRES)
    bx, by, x, y = [axis[usable] for axis in (all_bx, all_by, all_x, all_y)]
    needed = usable if inference is None else usable | inference
    for i, j in np.unique(np.column_stack([all_bx[needed], all_by[needed]]), axis=0):
        held = (bx == i) & (by == j)
        distance_x = np.maximum.reduce([i * BLOCK_METRES - x, x - (i + 1) * BLOCK_METRES, np.zeros(x.size)])
        distance_y = np.maximum.reduce([j * BLOCK_METRES - y, y - (j + 1) * BLOCK_METRES, np.zeros(y.size)])
        train = ~held & (np.hypot(distance_x, distance_y) >= VALIDATION_BUFFER_METRES)
        yield f"{i}_{j}", train, held


def linear_scores(training, classes, testing):
    """Class-balanced, regularized linear discriminant model with fixed settings."""
    groups = [training[classes == key] for key in CLASSES]
    mean, scale = training.mean(axis=0), training.std(axis=0)
    scale = np.where(scale > 1e-8, scale, 1.)
    groups = [(group - mean) / scale for group in groups]
    centroids = np.array([group.mean(axis=0) for group in groups])
    covariances = [(group - center).T @ (group - center) / len(group) for group, center in zip(groups, centroids)]
    coefficients = np.linalg.solve(np.mean(covariances, axis=0) + np.eye(training.shape[1]) * .10, centroids.T)
    scores = ((testing - mean) / scale) @ coefficients - .5 * (centroids.T * coefficients).sum(axis=0)
    return softmax(scores, axis=1)


def binary_counts(truth, positive):
    return np.array([np.count_nonzero((truth == 1) & ~positive), np.count_nonzero((truth == 1) & positive),
                     np.count_nonzero((truth > 1) & ~positive), np.count_nonzero((truth > 1) & positive)])


def balanced_ndvi_threshold(ndvi, truth):
    """Optimize the diagnostic NDVI cutpoint using the training block data alone."""
    order = np.argsort(ndvi)
    ranked = ndvi[order]
    positives = truth[order] > 1
    positive_count, negative_count = positives.sum(), (~positives).sum()
    first_in_group = np.r_[0, np.flatnonzero(ranked[1:] > ranked[:-1]) + 1, len(ranked)]
    false_negative = np.r_[0, np.cumsum(positives)][first_in_group]
    true_negative = first_in_group - false_negative
    balance = true_negative / negative_count + (positive_count - false_negative) / positive_count
    winner = first_in_group[np.flatnonzero(np.isclose(balance, balance.max(), rtol=0, atol=1e-12))[0]]
    if winner == len(ranked):
        return np.nextafter(float(ranked[-1]), np.inf)
    if winner == 0:
        return float(ranked[0])
    return (float(ranked[winner - 1]) + float(ranked[winner])) / 2


def balanced_accuracy(matrix):
    tn, fp, fn, tp = matrix.T
    with np.errstate(invalid="ignore", divide="ignore"):
        return .5 * (tn / (tn + fp) + tp / (tp + fn))


def binary_auc(truth, score):
    positive = truth > 1
    npos, nneg = positive.sum(), (~positive).sum()
    if not npos or not nneg:
        return None
    return rounded((rankdata(score)[positive].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def classifier_metrics(truth, positive, score, darkness, category, scope):
    truth, positive, score, darkness = [values[scope] for values in (truth, positive, score, darkness)]
    tn, fp, fn, tp = binary_counts(truth, positive)
    dark_background = (truth == 1) & darkness
    correct = np.stack([truth == code for code in CLASSES], axis=1)
    result = {
        "n_pixels": len(truth), "confusion": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "balanced_accuracy": rounded(balanced_accuracy(np.array([tn, fp, fn, tp]))),
        "auc": binary_auc(truth, score),
        "precision_vegetation": rounded(tp / (tp + fp)) if tp + fp else None,
        "f1_vegetation": rounded(2 * tp / (2 * tp + fp + fn)) if 2 * tp + fp + fn else None,
        "recall_by_reference": {
            label: {"n": int(rows.sum()), "rate": rounded(np.mean(positive[rows] == (code > 1))) if rows.any() else None}
            for code, label, rows in zip(CLASSES, CLASSES.values(), correct.T)},
        "dark_background": {"n": int(dark_background.sum()),
                            "false_positive_rate": rounded(np.mean(positive[dark_background]))
                            if dark_background.any() else None},
    }
    if category is not None:
        result["three_class_confusion"] = [[int(np.count_nonzero((truth == expected) & (category[scope] == found)))
                                            for found in CLASSES] for expected in CLASSES]
        result["three_class_macro_recall"] = (rounded(np.mean([row[i] / sum(row) for i, row in
                                                               enumerate(result["three_class_confusion"])]))
                                              if all(sum(row) for row in result["three_class_confusion"]) else None)
    return result


def paired_improvement(truth, rival, candidate, blocks, scope, darkness):
    keep = np.unique(blocks[scope])
    if len(keep) < MIN_BOOTSTRAP_BLOCKS:
        return None
    pool = [np.array([binary_counts(truth[rows], method[rows]) for block in keep
                      if (rows := (blocks == block) & scope).any()]) for method in (rival, candidate)]
    rng = np.random.default_rng(3931)
    picks = rng.integers(0, len(keep), size=(1500, len(keep)))
    differences = balanced_accuracy(pool[1][picks].sum(axis=1)) - balanced_accuracy(pool[0][picks].sum(axis=1))
    valid = np.isfinite(differences)
    if valid.sum() < 1000:
        return None
    observed = balanced_accuracy(pool[1].sum(axis=0)) - balanced_accuracy(pool[0].sum(axis=0))
    result = {"balanced_accuracy_delta_pp": rounded(100 * observed, 2),
              "ci95_pp": [rounded(100 * value, 2) for value in np.percentile(differences[valid], [2.5, 97.5])],
              "n_spatial_blocks": len(keep)}
    for key, group in [("low_recall", truth == 2), ("dark_background_false_positive", (truth == 1) & darkness)]:
        pool = np.array([[(candidate[rows].sum() - rival[rows].sum()), rows.sum()]
                         for block in keep for rows in [(blocks == block) & scope & group]])
        if np.count_nonzero(pool[:, 1]) < MIN_BOOTSTRAP_BLOCKS:
            continue
        event_delta, n_test = pool[picks].sum(axis=1).T
        rate = np.divide(event_delta, n_test, out=np.full(n_test.shape, np.nan), where=n_test != 0)
        result[key] = {"delta_pp": rounded(100 * pool[:, 0].sum() / pool[:, 1].sum(), 2),
                       "ci95_pp": [rounded(100 * value, 2) for value in np.nanpercentile(rate, [2.5, 97.5])]}
    return result


def representative_2021(records, design_area):
    phases = {}
    preferred = {"spring": date(2021, 5, 18), "summer": date(2021, 7, 27), "autumn": date(2021, 10, 20)}
    for phase, target in preferred.items():
        options = []
        for scene, arrays in records:
            if scene.time.year != 2021 or season(scene) != phase:
                continue
            values = arrays[20]
            quality = design_area[values["qa"] == 1].sum() / design_area.sum()
            if quality < .4:
                continue
            full = {"bsi", "ndre"} <= values.keys()
            options.append(((quality >= .8, full if phase == "summer" else True,
                              -abs((scene.time.date() - target).days), quality), scene, values))
        if options:
            _, scene, values = max(options, key=lambda option: option[0])
            phases[phase] = scene, values
    return phases


def spectral_decisions(scores, brightness):
    sorted_scores = np.sort(scores, axis=1)
    assigned = (sorted_scores[:, -1] >= MIN_CLASS_SCORE) & (
        sorted_scores[:, -1] - sorted_scores[:, -2] >= MIN_CLASS_MARGIN) & (brightness >= BRIGHTNESS_DARK)
    return np.where(assigned, np.argmax(scores, axis=1) + 1, 4).astype(np.uint8)


def validate_reference(records, reference, grid, target_area, core):
    phases = representative_2021(records, target_area)
    details = {
        "reference": "ESA WorldCover 2021 v200",
        "status": "insufficient_reference",
        "classes": CLASSES,
        "reference_by_class": {label: list(WC_GROUPS[key]) for key, label in CLASSES.items()},
        "reference_min_group_share": .75,
        "anchor_scenes": {name: {"scene_id": scene.id, "date": scene.time.date().isoformat()}
                          for name, (scene, _) in phases.items()},
        "block_m": BLOCK_METRES, "buffer_m": VALIDATION_BUFFER_METRES,
        "dark_reflectance_cutoff": BRIGHTNESS_DARK,
        "protocol": [
            "所有对照按共同有效的 20 米样本比较；2021 年世界覆盖类别聚合分组，组内占比至少 75%。",
            "400 米空间整块轮流留出，距留出块 80 米以内样本不训练。类别均权、标准化与线性判别参数仅用训练块拟合。",
            "特征与正则强度固定；二元NDVI阈值只在各训练折中最大化训练均衡准确率。"
            "留出结果用于量化差异；未依结果挑选阈值、特征或正则系数。",
            "WorldCover 本身使用 Sentinel-1/2，检验的是参考图一致性。低植被参考混合草地与灌木，背景参考含建成地和裸地／稀疏植被。",
            "暗背景指参照为背景且红光加近红外反射率低于 0.16；其中矿区煤面、阴湿裸地和其他材料的比例未知。",
        ],
        "models": {},
        "paired_comparisons": {},
    }
    if "summer" not in phases:
        return details, None
    _, summer = phases["summer"]
    features = {"fit_ndvi": [summer["ndvi"]]}
    if {"ndre", "bsi"} <= summer.keys():
        features["summer_spectral"] = [summer[name] for name in ("msavi2", "nirv", "ndre", "bsi")]
        if {"spring", "autumn"} <= phases.keys():
            contrast = []
            for phase in ("spring", "autumn"):
                contrast.extend(summer[name] - phases[phase][1][name] for name in ("msavi2", "nirv"))
            features["seasonal_spectral"] = [*features["summer_spectral"], *contrast]
    ref = reference["groups"]
    usable = (ref > 0) & np.logical_and.reduce([np.isfinite(column) for columns in features.values() for column in columns])
    truth = ref[usable]
    matrix = {name: np.column_stack([column[usable] for column in columns]) for name, columns in features.items()}
    results = {name: np.full((truth.size, len(CLASSES)), np.nan) for name in features}
    tuned_ndvi = np.zeros(truth.size, dtype=bool)
    ndvi_support = matrix["fit_ndvi"][:, 0]
    published = None
    inference = None
    if "summer_spectral" in features:
        inference = (target_area > 0) & np.logical_and.reduce([np.isfinite(column) for column in features["summer_spectral"]])
        bx, by, _, _ = block_indices(grid, BLOCK_METRES)
        published = {"codes": np.zeros(grid.shape, dtype=np.uint8), "inference": inference,
                     "scene_id": phases["summer"][0].id, "date": phases["summer"][0].time.date().isoformat()}
    blocks = np.empty(truth.size, dtype="U20")
    folds = []
    for key, train, held in spatial_holdouts(grid, usable, inference):
        blocks[held] = key
        counts = {label: int(np.count_nonzero(truth[train] == code)) for code, label in CLASSES.items()}
        tested = min(counts.values()) >= 25
        cutpoint = balanced_ndvi_threshold(ndvi_support[train], truth[train]) if tested else None
        folds.append({"id": key, "n_train_by_ref": counts, "n_test": int(held.sum()), "used": tested,
                      "trained_ndvi_cutpoint": rounded(cutpoint) if cutpoint is not None else None})
        if tested:
            tuned_ndvi[held] = ndvi_support[held] >= cutpoint
            for name, values in matrix.items():
                if held.any():
                    results[name][held] = linear_scores(values[train], truth[train], values[held])
            if published is not None:
                i, j = map(int, key.split("_"))
                part = inference & (bx == i) & (by == j)
                if part.any():
                    predict = np.column_stack([column[part] for column in features["summer_spectral"]])
                    scores = linear_scores(matrix["summer_spectral"][train], truth[train], predict)
                    published["codes"][part] = spectral_decisions(scores, summer["brightness"][part])
    kept = np.isfinite(results["fit_ndvi"][:, 0])
    details["folds"] = folds
    details["unsampled_reference_pixels"] = int((~kept).sum())
    if not kept.any() or np.unique(truth[kept]).size != len(CLASSES):
        return details, None
    details["status"] = "reference_agreement"
    truth, blocks = truth[kept], blocks[kept]
    def subset(values):
        return values[usable][kept]

    ndvi = subset(summer["ndvi"])
    baseline = subset(summer["baseline"])
    threshold = BASELINE_THRESHOLDS["transition_fvc"]
    binary = {"v2_fixed_fvc": baseline >= threshold * 100, "tuned_ndvi": tuned_ndvi[kept]}
    scores = {"v2_fixed_fvc": (ndvi, None), "tuned_ndvi": (ndvi, None)}
    darkness = subset(summer["brightness"]) < BRIGHTNESS_DARK
    scopes = {"local_context": np.ones(truth.shape, dtype=bool),
              "design_core": subset(core & (target_area >= .03))}
    for name, fitted in results.items():
        vegetation_score = 1 - fitted[kept, 0]
        binary[name] = vegetation_score >= .5
        scores[name] = (vegetation_score, np.argmax(fitted[kept], axis=1) + 1)

    structure = subset(reference["tall_share"])
    categories = list(scores)
    for name, (score, category) in scores.items():
        model = {}
        for scope, mask in scopes.items():
            model[scope] = classifier_metrics(truth, binary[name], score, darkness, category, mask)
            tall_score = results[name][kept, 2] if name in results else ndvi
            valid_structure = mask & np.isfinite(structure) & (truth >= 2)
            support = int(valid_structure.sum())
            rho = None
            if support >= 25 and np.unique(structure[valid_structure]).size > 1 and np.unique(tall_score[valid_structure]).size > 1:
                rho = rounded(spearmanr(structure[valid_structure], tall_score[valid_structure]).statistic)
            model[scope]["independent_sensor_structure"] = {
                "n_pixels": support, "spearman_tall_canopy_share": rho,
                "reference": "Meta/WRI Maxar 高度≥5 m 有效面积比例，仅在世界覆盖植被样本上比较",
            }
        details["models"][name] = model
    matches = [("v2_fixed_fvc", name) for name in categories[1:]]
    for name in categories[3:]:
        matches.extend([("tuned_ndvi", name), ("fit_ndvi", name)])
    if "seasonal_spectral" in scores:
        matches.append(("summer_spectral", "seasonal_spectral"))
    for rival, candidate in matches:
        details["paired_comparisons"][f"{candidate}_vs_{rival}"] = {
            scope: paired_improvement(truth, binary[rival], binary[candidate], blocks, mask, darkness)
            for scope, mask in scopes.items()}
    if published is not None:
        evaluated = subset(published["codes"])
        label_support = scopes["design_core"] & (evaluated > 0)
        assigned = label_support & (evaluated < 4)
        details["published_layer"] = {
            "method": "summer_spectral", "map_id": "spectral_strata_2021",
            "scene_id": published["scene_id"], "dark_reflectance_cutoff": BRIGHTNESS_DARK,
            "minimum_relative_score": MIN_CLASS_SCORE, "minimum_score_margin": MIN_CLASS_MARGIN,
            "design_core_reference_pixels": int(label_support.sum()),
            "design_core_assigned_pixels": int(assigned.sum()),
            "design_core_abstained_pixels": int((label_support & ~assigned).sum()),
            "design_core_assigned_accuracy": rounded(np.mean(evaluated[assigned] == truth[assigned]))
            if assigned.any() else None,
            "scope": "仅 2021 年盛夏，400 m 留出块及其 80 m 缓冲范围不参与训练。"
                     "暗背景或判别得分偏低的像元归入未定类别。得分表示类别间的相对差异。",
        }
    return details, published


def common_land(before, after):
    return (before[20]["qa"] == 1) & (after[20]["qa"] == 1)


def day_of_year(scene):
    return date(2000, scene.time.month, scene.time.day).timetuple().tm_yday


def comparable_pairs(records, area, *, fixed_years=None):
    years = {}
    for scene, values in records:
        phase = season(scene)
        quality = area[values[20]["qa"] == 1].sum() / area.sum()
        if quality >= LAND_THRESHOLD and phase:
            years.setdefault(phase, {}).setdefault(scene.time.year, []).append((scene, values))
    for phase, by_year in years.items():
        ordered_years = sorted(by_year)
        for year in ordered_years[1:]:
            if fixed_years and year != fixed_years[1]:
                continue
            candidates = [
                (year - earlier, abs(day_of_year(old[0]) - day_of_year(new[0])), old, new)
                for earlier in ordered_years if earlier < year
                if not fixed_years or earlier == fixed_years[0]
                for new in by_year[year] for old in by_year[earlier]
                if abs(day_of_year(old[0]) - day_of_year(new[0])) <= PAIR_DAYS
            ]
            # Anchor a pair to the nearest earlier year, then recover the closest month/day match.
            candidates.sort(key=lambda candidate: (candidate[0], candidate[1], -candidate[3][0].time.timestamp()))
            for _, delta, old, new in candidates:
                if area[common_land(old[1], new[1])].sum() >= LAND_THRESHOLD * area.sum():
                    yield phase, delta, old, new
                    break


def spatial_interval(delta, area, valid, block_id):
    blocks, index = np.unique(block_id[valid], return_inverse=True)
    if blocks.size < MIN_BOOTSTRAP_BLOCKS:
        return None, int(blocks.size)
    values, weights = delta[valid], area[valid]
    weighted = np.bincount(index, weights=values * weights)
    totals = np.bincount(index, weights=weights)
    picks = np.random.default_rng(2567).integers(0, blocks.size, size=(1500, blocks.size))
    sample = weighted[picks].sum(axis=1) / totals[picks].sum(axis=1)
    return [rounded(value) for value in np.percentile(sample, [2.5, 97.5])], int(blocks.size)


def change_signal(before, after, area):
    first, last = before[20], after[20]
    common = common_land(before, after) & (area > 0)
    soil = last["msavi2"] - first["msavi2"]
    nirv = last["nirv"] - first["nirv"]
    good = common & np.isfinite(soil) & np.isfinite(nirv)
    edge = last["ndre"] - first["ndre"] if "ndre" in first.keys() & last.keys() else np.full(soil.shape, np.nan)
    gain = good & (soil >= CONCORDANCE["msavi2"]) & (nirv >= CONCORDANCE["nirv"])
    loss = good & (soil <= -CONCORDANCE["msavi2"]) & (nirv <= -CONCORDANCE["nirv"])
    gain &= ~np.isfinite(edge) | (edge >= -CONCORDANCE["ndre_opposing"])
    loss &= ~np.isfinite(edge) | (edge <= CONCORDANCE["ndre_opposing"])
    code = np.zeros(area.shape, dtype=np.uint8)
    code[good] = 1
    code[_patch_mask(gain, area, CONCORDANCE["min_patch_ha"])] = 2
    code[_patch_mask(loss, area, CONCORDANCE["min_patch_ha"])] = 3
    return code


def compare_pair(old, new, area, core, block_id, phase, day_gap):
    before, after = old[1], new[1]
    first, last = before[20], after[20]
    common = common_land(before, after)
    summary = {}
    for name in (*METRICS, "baseline"):
        if name not in first.keys() & last.keys():
            continue
        delta = last[name] - first[name]
        stats_before = stats(first[name], area, 20, common & np.isfinite(last[name]))
        stats_after = stats(last[name], area, 20, common & np.isfinite(first[name]))
        valid = common & (area > 0) & np.isfinite(delta)
        estimate = stats(delta, area, 20, valid)
        ci, count = spatial_interval(delta, area, valid, block_id)
        summary[name] = {"before_mean": stats_before["mean"], "after_mean": stats_after["mean"],
                         "mean_delta": estimate["mean"], "ci95": ci, "n_spatial_blocks": count,
                         "common_ha": estimate["valid_ha"],
                         "core_mean_delta": stats(delta, area, 20, valid & core)["mean"]}
    change = change_signal(before, after, area)
    common_ha = area[common].sum()
    return {
        "season": phase, "day_of_year_gap": day_gap,
        "before_scene_id": old[0].id, "after_scene_id": new[0].id,
        "before_date": old[0].time.date().isoformat(), "after_date": new[0].time.date().isoformat(),
        "resolution_m": 20, "quality": {"common_ha": rounded(common_ha),
                                        "common_fraction": rounded(common_ha / area.sum())},
        "indices": summary,
        "change": {"increase_candidate_ha": rounded(area[change == 2].sum()),
                   "decrease_candidate_ha": rounded(area[change == 3].sum()),
                   "other_observed_ha": rounded(area[change == 1].sum()),
                   "unsupported_ha": rounded(area[change == 0].sum())},
    }


def phase_profiles(records, area, reference):
    anchors = {"spring": (5, 18), "summer": (7, 27), "autumn": (10, 20)}
    local = {}
    for scene, arrays in records:
        phase = season(scene)
        if not phase:
            continue
        coverage = area[arrays[20]["qa"] == 1].sum() / area.sum()
        if coverage < LAND_THRESHOLD:
            continue
        anchor = date(scene.time.year, *anchors[phase])
        key = (scene.time.year, phase)
        rank = (abs((scene.time.date() - anchor).days), -coverage)
        if key not in local or rank < local[key][0]:
            local[key] = rank, scene, arrays[20]
    result = []
    for year in sorted({year for year, _ in local}):
        if (year, "summer") not in local:
            continue
        _, summer, summer_data = local[year, "summer"]
        for phase in ("spring", "autumn"):
            if (year, phase) not in local:
                continue
            _, shoulder, shoulder_data = local[year, phase]
            common = (summer_data["qa"] == 1) & (shoulder_data["qa"] == 1)
            if area[common].sum() < LAND_THRESHOLD * area.sum():
                continue
            result.append({
                "year": year, "shoulder": phase, "summer_date": summer.time.date().isoformat(),
                "shoulder_date": shoulder.time.date().isoformat(),
                "summer_scene_id": summer.id, "shoulder_scene_id": shoulder.id,
                "common_ha": rounded(area[common].sum()),
                "strata": {label: {name: stats(summer_data[name] - shoulder_data[name], area, 20,
                                               common & (reference["groups"] == key))
                                   for name in METRICS if name in summer_data.keys() & shoulder_data.keys()}
                           for key, label in CLASSES.items()},
            })
    return result


MAP_DETAILS = {
    "ndvi": ("NDVI 绿度", "index", [0., .9], "vegetation"),
    "msavi2": ("MSAVI2 背景调节绿度", "index", [0., .65], "vegetation"),
    "nirv": ("NIRv 近红外植被信号", "index", [0., .4], "vegetation"),
    "ndre": ("NDRE 红边", "index", [0., .55], "vegetation"),
    "bsi": ("BSI 裸地背景", "index", [-.55, .55], "diverging"),
    "baseline": ("2.0 假设端点覆盖度估计", "%", [0, 100], "vegetation"),
    "qa": ("影像质量有效范围", "class", [0, 2], "quality"),
    "delta_msavi2": ("同期 MSAVI2 变化", "index", [-.25, .25], "diverging"),
    "delta_nirv": ("同期 NIRv 变化", "index", [-.16, .16], "diverging"),
    "delta_ndre": ("同期 NDRE 变化", "index", [-.2, .2], "diverging"),
    "change": ("同期光谱变化候选", "class", [1, 3], "change"),
    "worldcover_2021": ("2021 世界覆盖参照", "class", [10, 100], "worldcover"),
    "tall_canopy_share": ("历史高度≥5 m 冠层参照", "fraction", [0., 1.], "vegetation"),
    "spectral_strata_2021": ("2021 盛夏光谱判别（空间留出）", "class", [1, 4], "spectral_strata"),
}
MAP_CATEGORIES = {
    "qa": {0: "无有效观测", 1: "有效陆地", 2: "水面"},
    "change": {1: "其他已观测", 2: "增强候选", 3: "减弱候选"},
    "worldcover_2021": WC_LABELS,
    "spectral_strata_2021": {1: "背景", 2: "低植被光谱", 3: "树木冠层光谱", 4: "未定"},
}


def write_json(path, value, compact=False):
    path.parent.mkdir(exist_ok=True, parents=True)
    payload = json.dumps(value, allow_nan=False, ensure_ascii=False,
                         indent=None if compact else 2, separators=(",", ":") if compact else None)
    staged = path.with_name(f".{path.name}.tmp")
    staged.write_text(payload + "\n", encoding="utf-8")
    staged.replace(path)


def write_map(data, name, grid, area, values, provenance):
    label, unit, levels, ramp = MAP_DETAILS[name]
    presence = (area > 0) & np.isfinite(values)
    if not presence.any():
        return None
    # Keep the full evaluated support; the raster never resamples 20 m red edge to 10 m.
    matrix = np.full(grid.shape, None, dtype=object)
    matrix[presence] = values[presence].astype(float).round(4)
    filename = f"maps/{name}.json"
    height, width = grid.shape
    locations = [(0, 0), (width, 0), (width, height), (0, height), (0, 0)]
    projected = [grid.affine @ corner for corner in locations]
    corners = list(zip(*transform(grid.crs, WGS84, *zip(*projected))))
    xs, ys = zip(*corners)
    metadata = {"id": name, "label": label, "url": filename, "resolution_m": grid.resolution,
                "bounds_wgs84": [min(xs), min(ys), max(xs), max(ys)],
                "unit": unit, "range": levels, "color_ramp": ramp, **provenance}
    if name in MAP_CATEGORIES:
        metadata["categories"] = MAP_CATEGORIES[name]
    write_json(data / filename, {**metadata, "width": grid.shape[1], "height": grid.shape[0],
                                "crs": grid.crs.to_string(), "transform": list(grid.affine)[:6],
                                "corners": corners, "values": matrix.tolist()}, compact=True)
    return metadata


def write_maps(data, records, grids, union, reference, spectral):
    options = [(scene, arrays) for scene, arrays in records if season(scene) and
               union[20][arrays[20]["qa"] == 1].sum() >= LAND_THRESHOLD * union[20].sum()]
    map_inputs = []
    if options:
        scene, values = options[-1]
        for name in (*METRICS, "baseline", "qa"):
            resolution = 20 if name in ("ndre", "bsi") else min(values)
            if name in values[resolution]:
                map_inputs.append((name, resolution, values[resolution][name],
                                   {"date": scene.time.date().isoformat(), "scene_id": scene.id}))
    pairs = list(comparable_pairs(records, union[20]))
    if pairs:
        _, gap, old, new = max(pairs, key=lambda pair: pair[3][0].time)
        first, last = old[1][20], new[1][20]
        common = common_land(old[1], new[1])
        provenance = {"before_date": old[0].time.date().isoformat(), "after_date": new[0].time.date().isoformat(),
                      "before_scene_id": old[0].id, "after_scene_id": new[0].id, "day_of_year_gap": gap}
        for name in ("msavi2", "nirv", "ndre"):
            if name in first.keys() & last.keys():
                map_inputs.append((f"delta_{name}", 20, np.where(common, last[name] - first[name], np.nan), provenance))
        categories = change_signal(old[1], new[1], union[20])
        map_inputs.append(("change", 20, np.where(categories, categories, np.nan), provenance))
        patches = []
        for polygon, value in shapes(categories, mask=categories >= 2, transform=grids[20].affine):
            # Full pixel footprints are useful for locating candidates; zone totals use fractional areas.
            patches.append({"type": "Feature", "geometry": transform_geom(grids[20].crs, WGS84, polygon),
                            "properties": {"code": int(value), "label": MAP_CATEGORIES["change"][int(value)],
                                           "pixel_footprint": True, **provenance}})
        write_json(data / "maps/change_patches.geojson", {"type": "FeatureCollection", "features": patches}, compact=True)
    map_inputs.extend([("worldcover_2021", 10, reference["wc10"], {"year": 2021}),
                       ("tall_canopy_share", 20, reference["tall_share"], {"historical_reference": True})])
    if spectral is not None:
        codes = spectral["codes"]
        provenance = {"date": spectral["date"], "scene_id": spectral["scene_id"], "method": "summer_spectral",
                      "boundaries_url": "maps/spectral_strata_2021.geojson"}
        map_inputs.append(("spectral_strata_2021", 20, np.where(codes > 0, codes, np.nan), provenance))
        boundaries = [{"type": "Feature", "geometry": transform_geom(grids[20].crs, WGS84, polygon),
                       "properties": {"code": int(value), "label": MAP_CATEGORIES["spectral_strata_2021"][int(value)],
                                      "pixel_footprint": True}}
                      for polygon, value in shapes(codes, mask=codes > 0, transform=grids[20].affine)]
        write_json(data / provenance["boundaries_url"], {"type": "FeatureCollection", "features": boundaries}, compact=True)
    maps = [write_map(data, name, grids[resolution], union[resolution], values, meta)
            for name, resolution, values, meta in map_inputs]
    return [item for item in maps if item is not None]


def assessment(root, data):
    if not data.is_absolute():
        data = root / data
    zones_path = data / "design_zones.geojson"
    zones = json.loads(zones_path.read_text(encoding="utf-8-sig"))["features"]
    identifiers = [zone["properties"]["id"] for zone in zones]
    if not identifiers or len(set(identifiers)) != len(identifiers):
        raise ValueError("设计参考区须非空且各编号唯一")
    analysis_zones = []
    for zone in zones:
        props = zone["properties"]
        geometry = props.get("analysis_geometry") if "eligible" in props else zone["geometry"]
        if props.get("eligible", True) and geometry:
            analysis_zones.append({**zone, "geometry": geometry})
    if not analysis_zones:
        raise ValueError("设计参考区没有可量化分析的核心几何")
    eligible_ids = [zone["properties"]["id"] for zone in analysis_zones]
    inputs = image_inputs(root, data)
    anchor = min((scene.primary_band for scene, _ in inputs), key=lambda band: band.native_m)
    grids, zone_areas = observation_grids(analysis_zones, anchor)
    union = {resolution: np.maximum.reduce([zone_areas[key, resolution][0] for key in eligible_ids])
             for resolution in grids}
    union_core = union[20] > 0
    reference = references_for_grid(data, grids)
    records = []
    scenes = []
    for scene, path in inputs:
        arrays = cached_scene_arrays(scene, grids)
        if not arrays:
            continue
        records.append((scene, arrays))
        bands = {name: {"native_m": band.native_m, "scale": band.scale, "offset": band.offset, "href": band.href,
                        "sha256": band.sha256} for name, band in scene.bands.items()}
        scenes.append({"id": scene.id, "scene_id": scene.id, "item_id": scene.item_id,
                       "date": scene.time.date().isoformat(), "acquired_utc": stamp(scene), "source": scene.source,
                       "platform": scene.platform, "resolution_m": min(arrays), "season": season(scene),
                       "path": path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name,
                       "bands": bands})

    bx, by, _, _ = block_indices(grids[20], CHANGE_BLOCK_METRES)
    block_id = (bx - bx.min()) * (by.max() - by.min() + 1) + by - by.min()
    validation, spectral = validate_reference(records, reference, grids[20], union[20], union_core)
    output_zones, latest = [], []
    for zone in zones:
        props = zone["properties"]
        meta = {"id": props["id"], "name": props["name"], "area_ha": props.get("area_ha"),
                "eligible": props["id"] in eligible_ids, "geometry_status": props.get("boundary_status"),
                "spatial_uncertainty_m": props.get("spatial_uncertainty_m"),
                "acceptance_eligible": props.get("acceptance_eligible", False)}
        if not meta["eligible"]:
            output_zones.append({**meta, "status": "withheld", "analysis_area_ha": None, "reference": None,
                                 "observations": [], "comparisons": [], "reference_2021_2025_comparisons": [],
                                 "phenology": [], "spectral_strata_2021": None})
            continue
        area, core = zone_areas[props["id"], 20]
        areas = {resolution: zone_areas[props["id"], resolution] for resolution in grids}
        pairs = [compare_pair(old, new, area, core, block_id, phase, day_gap)
                 for phase, day_gap, old, new in comparable_pairs(records, area)]
        pairs.sort(key=lambda pair: (pair["after_date"], pair["before_date"]))
        if pairs:
            latest.append({"zone_id": props["id"], **pairs[-1]})
        fixed = [compare_pair(old, new, area, core, block_id, phase, day_gap)
                 for phase, day_gap, old, new in comparable_pairs(records, area, fixed_years=(2021, 2025))]
        spectral_summary = None
        if spectral is not None:
            codes = spectral["codes"]
            area_by_class = {key: rounded(area[codes == index].sum())
                             for index, key in {**CLASSES, 4: "ambiguous", 0: "missing"}.items()}
            spectral_summary = {"date": spectral["date"], "scene_id": spectral["scene_id"], "resolution_m": 20,
                                "area_by_class_ha": area_by_class,
                                "missing_spectra_ha": rounded(area[~spectral["inference"]].sum()),
                                "insufficient_training_ha": rounded(area[spectral["inference"] & (codes == 0)].sum())}
        output_zones.append({
            **meta, "status": "evaluated", "analysis_area_ha": rounded(area.sum()),
            "reference": {**zone_reference(reference, area),
                          "boundary_core_ha": rounded(area[core].sum()),
                          "boundary_core_fraction": rounded(area[core].sum() / area.sum())},
            "observations": [observation(scene, arrays, areas, reference) for scene, arrays in records],
            "comparisons": pairs, "reference_2021_2025_comparisons": fixed,
            "phenology": phase_profiles(records, area, reference), "spectral_strata_2021": spectral_summary,
        })
    input_files = [zones_path, data / "worldcover2021.tif", data / "canopy_structure.tif"]
    sources = {"files": [{"filename": input_path.name, "sha256": _sha256(input_path)}
                         for input_path in input_files if input_path.is_file()],
               "references": REFERENCES}
    result = {
        "schema_version": 1, "analysis_id": "xilutian21-s2-design-reference-v1",
        "methods": {
            "study": "抚顺西露天矿设计参考区 Sentinel-2 逐区评估",
            "native_resolutions_m": {"ndvi": [10, 20], "msavi2": [10, 20], "nirv": [10, 20],
                                     "ndre": [20], "bsi": [20]},
            "formulas": {"ndvi": "(B08 - B04) / (B08 + B04)",
                         "msavi2": "(2*B08 + 1 - sqrt((2*B08 + 1)^2 - 8*(B08 - B04))) / 2",
                         "nirv": "B08 * NDVI", "ndre": "(B8A - B05) / (B8A + B05)",
                         "bsi": "((B11 + B04) - (B08 + B02)) / ((B11 + B04) + (B08 + B02))"},
            "qa": "L2A 地表反射率，SCL 4/5 有效陆地，6 水面；排除质量异常及相邻 1 个原生质量像元（四邻接）。",
            "min_land_fraction": LAND_THRESHOLD, "compare_resolution_m": 20, "compare_max_doy_gap": PAIR_DAYS,
            "phenology_windows": SEASONS, "spatial_interval_block_m": CHANGE_BLOCK_METRES,
            "change_signal": CONCORDANCE, "baseline_2_0": {**CALIBRATION, "thresholds": BASELINE_THRESHOLDS},
            "boundary": "仅量化设计图已内缩核心，使用区内像元面积权重；边缘敏感性比较核心再内缩约 20 米的像元中心。"
                        "分区像元网格面积仅代表分析范围，位置有疑义的参考区仅提供示意。",
            "comparison": "同季节、跨年且相差至多 15 个季节日；至少 80% 分区陆地为共同有效。"
                          "区间为 100 m 空间块自助法，描述样区内空间抽样差异，尚未纳入几何定位、光照、物候错位或产品系统误差。",
            "interpretation": "光谱指数无量纲。变化候选结合 MSAVI2、NIRv 同向变化与可用红边反证；"
                              "2021 类别与历史高度仅提供参考分层，样地、树种、覆盖度及工程验收仍缺独立同期数据。",
        },
        "scenes": scenes, "zones": output_zones, "latest_comparisons": latest,
        "validation": validation, "maps": write_maps(data, records, grids, union, reference, spectral), "sources": sources,
    }
    write_json(data / "assessment.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="矿绿先锋2.0 应用目录")
    parser.add_argument("--data", type=Path, default=RELATIVE_DATA, help="输入和输出的数据目录")
    args = parser.parse_args()
    result = assessment(args.root.resolve(), args.data)
    print(f"assessment.json: {len(result['zones'])} zones, {len(result['scenes'])} scenes, "
          f"{len(result['maps'])} layers, {result['validation']['status']}")


if __name__ == "__main__":
    main()
