"""Publish the spatially held-out multi-season model and local relative-phase comparisons."""
from base64 import b64encode
from datetime import date
import hashlib
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import reproject, transform_geom
from rasterio.features import geometry_mask
from scipy.ndimage import distance_transform_edt

from greening_pixels import _scene
from remote23 import Archive, bands_on_grid, read_json
from xilutian_assess import (BLOCK_METRES, BRIGHTNESS_DARK, MIN_CLASS_MARGIN, MIN_CLASS_SCORE,
                             VALIDATION_BUFFER_METRES, balanced_ndvi_threshold, block_indices,
                             linear_scores, observation_grids, reference_layer, references_for_grid, scene_arrays,
                             spatial_holdouts, spectral_decisions, write_json)


ROOT = Path(__file__).resolve().parent
REL = Path("data/remote23/phenology")
ANCHORS = {2021: ("2021-05-18", "2021-07-27", "2021-10-20"),
           2025: ("2025-05-27", "2025-07-11", "2025-10-24")}
LABELS = {0: "输入缺测", 1: "背景", 2: "低植被光谱", 3: "树木冠层光谱", 4: "未定", 5: "训练支持不足"}
CLCD_CLASSES = {1: (7, 8), 2: (3, 4), 3: (2,)}
QUALITY = {0: "输入缺测", 1: "已判别", 2: "弱亮度或分类得分不足", 3: "训练样本不足"}
MIN_PHASE_COVERAGE = .70
MIN_PHASE_OVERLAP = .60
MIN_PHASE_SCENES = 6
MIN_PHASE_RANGE = 8
MAX_PHASE_GAP = .15
MAX_DAY_GAP = 45
MIN_REFERENCE_CELLS = 50
MAX_SMOOTH_NEIGHBOUR_DAYS = 28


def number(value, digits=4):
    return round(float(value), digits) if np.isfinite(value) else None


def groups(values, group_codes):
    return np.select([np.isin(values, codes) for codes in group_codes.values()],
                     list(group_codes), 0).astype("uint8")


def features(seasons):
    spring, summer, autumn = seasons
    hot = [summer[name] for name in ("msavi2", "nirv", "ndre", "bsi")]
    contrasts = [summer[name] - shoulder[name] for shoulder in (spring, autumn) for name in ("msavi2", "nirv")]
    return {"summer": np.stack(hot, axis=-1), "multi": np.stack([*hot, *contrasts], axis=-1),
            "ndvi": summer["ndvi"], "brightness": summer["brightness"]}


def classify(grid, data, reference):
    support = {year: np.all(np.isfinite(columns["multi"]), axis=2) for year, columns in data.items()}
    train_labelled = support[2021] & (reference > 0) & np.isfinite(data[2021]["ndvi"])
    labels = reference[train_labelled]
    training = {method: data[2021][method][train_labelled] for method in ("summer", "multi", "ndvi")}
    # One same spatial fold mask is used across times. Each prediction excludes its own block in 2021.
    target = np.logical_or.reduce(list(support.values()))
    bx, by, _, _ = block_indices(grid, BLOCK_METRES)
    products = {year: {method: np.zeros(grid.shape, "uint8") for method in ("summer", "multi", "ndvi")}
                for year in data}
    folds = []
    for key, train, held in spatial_holdouts(grid, train_labelled, target):
        ix, iy = map(int, key.split("_"))
        counts = np.bincount(labels[train], minlength=4)[1:4]
        calibrated = min(counts) >= 25
        cutoff = balanced_ndvi_threshold(training["ndvi"][train], labels[train]) if calibrated else None
        folds.append({"id": key, "n_training": counts.tolist(), "n_held_2021": int(held.sum()),
                      "calibrated": bool(calibrated), "ndvi_threshold": number(cutoff) if calibrated else None})
        for year, columns in data.items():
            choose = support[year] & (bx == ix) & (by == iy)
            if not choose.any():
                continue
            if not calibrated:
                for layer in products[year].values():
                    layer[choose] = 5
                continue
            for method in ("summer", "multi"):
                scores = linear_scores(training[method][train], labels[train], columns[method][choose])
                products[year][method][choose] = spectral_decisions(scores, columns["brightness"][choose])
            products[year]["ndvi"][choose] = np.where(columns["ndvi"][choose] >= cutoff, 2, 1)
    return products, folds


def score_metrics(matrix):
    n = int(np.sum(matrix))
    return {"matrix": matrix.tolist(), "pairs": n, "agreement": number(np.trace(matrix) / n) if n else None,
            "disagreement": number(1 - np.trace(matrix) / n) if n else None,
            "classes": [{"class": label, "reference_n": int(matrix[i, :].sum()),
                         "prediction_n": int(matrix[:, i].sum()),
                         "precision": number(matrix[i, i] / matrix[:, i].sum()) if matrix[:, i].sum() else None,
                         "recall": number(matrix[i, i] / matrix[i, :].sum()) if matrix[i, :].sum() else None}
                        for i, label in enumerate(("背景", "低植被", "林木冠层") if matrix.shape[0] == 3 else
                                                  ("背景", "植被"))]}


def confusion(truth, estimated, codes):
    return np.array([[np.count_nonzero((truth == expected) & (estimated == found))
                      for found in codes] for expected in codes])


def transfer_intervals(truth, models, selected, profile):
    names = ("summer", "multi", "ndvi")
    coords = np.indices(truth.shape)
    x = profile["transform"].c + (coords[1] + .5) * profile["transform"].a
    y = profile["transform"].f + (coords[0] + .5) * profile["transform"].e
    blocks = np.stack((np.floor(x[selected] / BLOCK_METRES), np.floor(y[selected] / BLOCK_METRES)), axis=1)
    groups, inverse = np.unique(blocks, axis=0, return_inverse=True)
    if len(groups) < 5:
        return None
    truth = truth[selected] >= 2
    correct = [((models[name][selected] >= 2) == truth).astype(float) for name in names]
    summed = np.array([np.bincount(inverse, weights=method, minlength=len(groups)) for method in correct])
    count = np.bincount(inverse)
    rng = np.random.default_rng(20251208)
    draws = rng.integers(0, len(groups), size=(1000, len(groups)))
    estimates = summed[:, draws].sum(axis=2) / count[draws].sum(axis=1)
    intervals = {method: [number(value) for value in np.percentile(series, (2.5, 97.5))]
                 for method, series in zip(names, estimates)}
    intervals["multi_minus_summer_pp"] = [number(value) for value in
                                           np.percentile(100 * (estimates[1] - estimates[0]), (2.5, 97.5))]
    return {"unit": "相对频率，差值用百分点", "block_m": BLOCK_METRES, "blocks": len(groups), "interval95": intervals}


def transfer(products, grid, path, zone_features, scope_geometry, *, audit=None):
    with rasterio.open(path) as src:
        ref = groups(src.read(1, masked=True).filled(0), CLCD_CLASSES)
        profile = src.profile.copy()
        shp = src.shape
    kwargs = dict(src_transform=grid.affine, src_crs=grid.crs, dst_transform=profile["transform"],
                  dst_crs=profile["crs"], resampling=Resampling.average)

    def fraction(mask):
        result = np.zeros(shp, "float32")
        reproject(mask.astype("float32"), result, **kwargs)
        return result

    def aggregate(codes, allowed):
        observed = fraction(codes > 0) >= .80
        supported = fraction((codes > 0) & (codes < 5)) >= .80
        shares = np.stack([fraction(codes == key) for key in allowed])
        assigned = shares.max(axis=0) >= .75
        value = np.where(assigned & supported, np.asarray(allowed)[shares.argmax(axis=0)], 0)
        return value, observed, supported

    # Erode the model grid by one rim of 20 m cells before 30 m aggregation.
    # This prevents GDAL average using a partial raster-edge sample as full support.
    full = np.pad(np.ones((grid.shape[0] - 2, grid.shape[1] - 2), dtype=bool), 1)
    overlap = fraction(full) >= .999
    models, observed, supported = {}, {}, {}
    for method, layer in products.items():
        models[method], observed[method], supported[method] = aggregate(layer, (1, 2) if method == "ndvi" else (1, 2, 3))
    assessments = {}
    scopes = {"near_mine": scope_geometry, **{f["properties"]["id"]: f["geometry"] for f in zone_features}}
    for scope_id, geometry in scopes.items():
        projected = transform_geom("EPSG:4326", profile["crs"], geometry)
        mask = geometry_mask([projected], out_shape=shp, transform=profile["transform"], invert=True)
        eligible = mask & overlap & (ref > 0)
        shared = eligible & np.logical_and.reduce([values > 0 for values in models.values()])
        if audit is not None:
            audit(scope_id, profile, eligible, shared, ref, models)
        summaries = {}
        for method, estimated in models.items():
            assigned = eligible & (estimated > 0)
            known = eligible & supported[method]
            scope_n = int(eligible.sum())
            predictions = confusion(np.minimum(ref[shared], 2), np.minimum(estimated[shared], 2), (1, 2))
            exact = (np.minimum(ref, 2) == estimated) if method == "ndvi" else (ref == estimated)
            summaries[method] = {"source_valid_cells": int((eligible & observed[method]).sum()),
                                 "assigned_cells": int(assigned.sum()),
                                 "missing_cells": int((eligible & ~observed[method]).sum()),
                                 "unsupported_training_cells": int((eligible & observed[method] & ~known).sum()),
                                 "abstained_cells": int((known & ~assigned).sum()),
                                 "assigned_fraction": number(assigned.sum() / scope_n) if scope_n else None,
                                 "correct_with_all_eligible_denominator": number((assigned & exact).sum() / scope_n)
                                 if scope_n else None,
                                 "three_class": score_metrics(confusion(ref[assigned], estimated[assigned], (1, 2, 3)))
                                 if method != "ndvi" else None, "paired_binary": score_metrics(predictions)}
            if method != "ndvi":
                summaries[method]["paired_three_class"] = score_metrics(confusion(ref[shared], estimated[shared], (1, 2, 3)))
        class_rows = summaries["multi"]["paired_three_class"]["classes"]
        insufficient = [row["class"] for row in class_rows if row["reference_n"] < 30 or row["prediction_n"] < 30 or
                        any(row[key] is None or row[key] < .60 for key in ("precision", "recall"))]
        assessments[scope_id] = {"native_30m_cells": int(mask.sum()), "eligible_landsat_cells": int(eligible.sum()),
                                 "paired_cells": int(shared.sum()), "methods": summaries,
                                 "screening_decision": {"status": "建议抽查分类薄弱区" if insufficient else
                                                        "达到宽类别筛查阈值",
                                                        "classes_failing_screen": insufficient},
                                 "binary_spatial_interval": transfer_intervals(ref, models, shared, profile)}
    return assessments


def grid_geometry(grid, margin=0):
    points = [grid.affine @ cell for cell in ((margin, margin), (grid.shape[1] - margin, margin),
              (grid.shape[1] - margin, grid.shape[0] - margin), (margin, grid.shape[0] - margin), (margin, margin))]
    return transform_geom(grid.crs, "EPSG:4326", {"type": "Polygon", "coordinates": [points]})


def spectral_contrast(data, grid, archive, worldcover):
    # Use stable annual classes solely to hold the spatial support and category fixed.
    clcd = {year: groups(reference_layer(path, 1, grid), CLCD_CLASSES)
            for year, path in archive.landsat.items()}
    before, after = data[2021], data[2025]
    common = np.isfinite(before["brightness"]) & np.isfinite(after["brightness"])
    layers = {
        "red": [y["brightness"] * (1 - y["ndvi"]) / 2 for y in (before, after)],
        "nir": [y["brightness"] * (1 + y["ndvi"]) / 2 for y in (before, after)],
        "ndvi": [y["ndvi"] for y in (before, after)]
    }
    rows = []
    for code in (1, 2, 3):
        support = common & (worldcover == code) & (clcd[2021] == code) & (clcd[2025] == code)
        rows.append({"group": code, "paired_20m_pixels": int(support.sum()),
                     "metrics": {key: {"before_mean": number(old[support].mean()), "after_mean": number(new[support].mean()),
                                       "mean_difference": number((new[support] - old[support]).mean())}
                                 for key, (old, new) in layers.items()} if support.sum() >= 25 else None})
    return {"dates": [ANCHORS[2021][1], ANCHORS[2025][1]], "groups": rows,
            "interpretation": "同类地表的过境光谱差综合反映观测条件、物候与地表状态。"}


def export_grid(output, year, grid, products, design_areas):
    metadata = []
    for method, values in products.items():
        quality = np.select((values == 0, values == 4, values == 5), (0, 2, 3), 1).astype("uint8")
        name = f"{year}_{method}"
        target = output / f"{name}.tif"
        temp = target.with_suffix(".part.tif")
        profile = dict(driver="GTiff", width=grid.shape[1], height=grid.shape[0], count=2, dtype="uint8",
                       crs=grid.crs, transform=grid.affine, compress="deflate")
        with rasterio.open(temp, "w", **profile) as dest:
            dest.write(values, 1)
            dest.write(quality, 2)
            dest.set_band_description(1, "Class code; 0 no input, 4 ambiguous, 5 insufficient training")
            dest.set_band_description(2, "Quality code")
            dest.update_tags(year=str(year), train_year="2021", validation="400 m evaluation block, 80 m exclusion buffer",
                             source_dates=",".join(ANCHORS[year]))
        temp.replace(target)
        with target.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        preview = {"width": grid.shape[1], "height": grid.shape[0], "geometry": grid_geometry(grid),
                   "values": b64encode(values.tobytes()).decode("ascii")}
        write_json(output / f"{name}.json", preview, compact=True)
        metadata.append({"id": name, "year": year, "method": method, "sha256": digest,
                         "dates": list(ANCHORS[year] if method in ("multi","adaptive","grass") else (ANCHORS[year][1],)),
                         "footprint_dates": list(ANCHORS[year]),
                         "zones": {zone_id: {"area_ha": number(area.sum()),
                                            "class_area_ha": {code: number(area[values == code].sum())
                                                              for code in LABELS}}
                                   for zone_id, area in design_areas.items()}})
    return metadata


def phase_track(records):
    supported = [item for item in records if item["cover_pct"] is not None]
    if len(supported) < MIN_PHASE_SCENES:
        return {"status": "有效过境少于 6 景", "days": records}
    if any(not any(int(item["date"][5:7]) in months for item in supported)
           for months in ((4, 5, 6), (7, 8), (9, 10))):
        return {"status": "缺春末、盛夏或秋季观测", "days": records}
    raw = np.array([item["cover_pct"] for item in supported])
    days = [date.fromisoformat(item["date"]) for item in supported]
    smoothed = np.array([np.median([raw[j] for j in range(max(0, i - 1), min(i + 2, len(days)))
                                    if abs((day - days[j]).days) <= MAX_SMOOTH_NEIGHBOUR_DAYS])
                         for i, day in enumerate(days)])
    bottom, top = np.percentile(smoothed, [10, 90])
    if top - bottom < MIN_PHASE_RANGE:
        return {"status": "绿度振幅小于 8 个百分点", "days": records, "amplitude_pp": number(top - bottom)}
    peak = supported[int(np.argmax(smoothed))]["date"]
    for item, trend in zip(supported, smoothed):
        relative = float(np.clip((trend - bottom) / (top - bottom), 0, 1))
        item.update(relative_phase=number(relative), smoothed_cover_pct=number(trend),
                    stage="高绿期" if relative >= .85 else "上升段" if item["date"] < peak else "回落段")
    return {"status": "可对齐", "peak_observation": peak, "low_pct": number(bottom), "high_pct": number(top),
            "amplitude_pp": number(top - bottom), "days": records}


def align_phase(first, candidates):
    if "stage" not in first:
        return []
    first_doy = date.fromisoformat(first["date"]).timetuple().tm_yday
    ranked = []
    for second in candidates:
        if second.get("stage") != first["stage"]:
            continue
        phase_gap = abs(first["relative_phase"] - second["relative_phase"])
        doy_gap = abs(first_doy - date.fromisoformat(second["date"]).timetuple().tm_yday)
        if phase_gap <= MAX_PHASE_GAP and doy_gap <= MAX_DAY_GAP:
            ranked.append((phase_gap, doy_gap, second["date"]))
    return sorted(ranked)


def local_phase(archive, features):
    first = groups(bands_on_grid(archive.landsat[2021], archive.profile), CLCD_CLASSES)
    last = groups(bands_on_grid(archive.landsat[2025], archive.profile), CLCD_CLASSES)
    design_masks = {f["properties"]["id"]: archive.mask(f["geometry"])[0] for f in features}
    core = np.logical_or.reduce(list(design_masks.values()))
    outside = distance_transform_edt(~core) >= 15
    sources = {}
    for code in (2, 3):
        wc = np.isin(archive.worldcover, (20, 30) if code == 2 else (10,))
        sources[code] = outside & (first == code) & (last == code) & wc
    years = {}
    for day in archive.scenes:
        year, month, _ = map(int, day.split("-"))
        if month not in range(4, 11):
            continue
        fvc = archive.scene_arrays(day)[0]["snap"]
        valid = np.isfinite(fvc)
        per_year = years.setdefault(year, {code: [] for code in sources})
        for code, reference in sources.items():
            area_size = int(reference.sum())
            usable = reference & valid
            n = int(usable.sum())
            fraction = n / area_size if area_size else 0
            per_year[code].append({"date": day, "valid_cells": n, "support_fraction": number(fraction),
                                   "cover_pct": number(np.median(fvc[usable])) if n >= MIN_REFERENCE_CELLS and
                                   fraction >= MIN_PHASE_COVERAGE else None})
    tracks = {year: {code: phase_track(records) for code, records in categories.items()} for year, categories in years.items()}
    comparisons = []
    for code, reference in sources.items():
        projected = tracks[2025][code]
        reference_count = int(reference.sum())
        for base_year in (2021, 2023):
            track = tracks[base_year][code]
            base = {item["date"]: item for item in track["days"]}
            anchors = ANCHORS[2021] if base_year == 2021 else ["2023-05-18", "2023-07-12", "2023-10-25"]
            for first_date, calendar_date in zip(anchors, ANCHORS[2025]):
                item = {"group": code, "before_date": first_date, "calendar_after": calendar_date,
                        "status": "没有同阶段且相位接近的充分共同观测", "cohort_cells": reference_count,
                        "tracks": [track["status"], projected["status"]]}
                comparisons.append(item)
                if reference_count < MIN_REFERENCE_CELLS:
                    item["status"] = f"固定参照仅 {reference_count} 个，少于 {MIN_REFERENCE_CELLS} 个"
                    continue
                if track["status"] != "可对齐" or projected["status"] != "可对齐":
                    item["status"] = f"{base_year} {track['status']}；2025 {projected['status']}"
                    continue
                if first_date not in base or "stage" not in base[first_date]:
                    item["status"] = "基期日期的参照有效比例不足"
                    continue
                first_values = archive.scene_arrays(first_date)[0]["snap"]
                for phase_gap, gap, match in align_phase(base[first_date], projected["days"]):
                    selected = archive.scene_arrays(match)[0]["snap"]
                    common = reference & np.isfinite(first_values) & np.isfinite(selected)
                    share = common.sum() / reference_count
                    if share < MIN_PHASE_OVERLAP or common.sum() < MIN_REFERENCE_CELLS:
                        continue
                    calendar = archive.scene_arrays(calendar_date)[0]["snap"]
                    triple = np.isfinite(first_values) & np.isfinite(selected) & np.isfinite(calendar)
                    zones = {}
                    for zone_id, scope in design_masks.items():
                        matched = scope & np.isfinite(first_values) & np.isfinite(selected)
                        all_three = triple & scope
                        zones[zone_id] = {
                            "pair_ha": archive.area(matched), "triple_ha": archive.area(all_three),
                            "triple_unknown_ha": archive.area(scope & ~triple),
                            "phase_change_pp": number((selected[all_three] - first_values[all_three]).mean()) if all_three.any() else None,
                            "calendar_change_pp": number((calendar[all_three] - first_values[all_three]).mean()) if all_three.any() else None,
                        }
                    item.update(status="已匹配", after_date=match, phase_gap=number(phase_gap), day_gap=gap,
                                stage=base[first_date]["stage"], reference_common_ha=archive.area(common),
                                reference_common_share=number(share), zones=zones)
                    break
    return {"reference_cells": {code: int(reference.sum()) for code, reference in sources.items()},
            "catalog_scenes": len(archive.scenes), "tracks": tracks, "comparisons": comparisons}


def classification_inputs(root=ROOT):
    archive = Archive(root)
    study = archive.study
    scene_dir = study / "imagery" / "data" / "imported"
    by_day = {}
    wanted = {*ANCHORS[2021], *ANCHORS[2025]}
    for path in scene_dir.glob("*/scene.json"):
        day = read_json(path)["acquired_utc"][:10]
        if day in wanted:
            by_day[day] = _scene(root, path)
    design = [{**feature, "geometry": feature["properties"]["analysis_geometry"]}
              for feature in archive.features if feature["properties"].get("analysis_geometry")]
    grids, zones = observation_grids(design, by_day[ANCHORS[2021][1]].primary_band)
    grid = grids[20]
    data = {year: features([scene_arrays(by_day[day], {20: grid})[20] for day in days])
            for year, days in ANCHORS.items()}
    references = references_for_grid(study, grids)
    return archive, design, grid, zones, by_day, data, references


def build(root=ROOT):
    output = root / REL
    output.mkdir(exist_ok=True, parents=True)
    archive, design, grid, zones, by_day, data, references = classification_inputs(root)
    reference = references["groups"]
    products, folds = classify(grid, data, reference)
    import sys
    from transfer_audit import evaluate
    adaptive, experiment = evaluate(root, output, archive, design, grid, data, references, products, sys.modules[__name__])
    areas = {f["properties"]["id"]: zones[f["properties"]["id"], 20][0] for f in design}
    maps = [item for year, raster in products.items() for item in export_grid(
        output, year, grid, {**raster,"adaptive":adaptive[year]["adaptive"],"grass":adaptive[year]["grass"]}, areas)]
    comparison = {year: transfer(products[year], grid, archive.landsat[year], design, grid_geometry(grid, 1)) for year in ANCHORS}
    manifest = {
        "experiment": experiment,
        "anchors": {year: [{"date": day, "id": by_day[day].id, "item_id": by_day[day].item_id,
                            "bands": {name: band.sha256 for name, band in by_day[day].bands.items()}}
                    for day in days] for year, days in ANCHORS.items()},
        "classes": LABELS, "quality": QUALITY, "maps": maps, "transfer": comparison, "phase": local_phase(archive, design),
        "summer_spectral_contrast": spectral_contrast(data, grid, archive, reference),
        "source": {"worldcover": "https://doi.org/10.5281/zenodo.7254221", "clcd": "https://doi.org/10.5281/zenodo.18180184"},
        "model": {"training_year": 2021, "evaluation_years": [2021, 2025], "spectral_pixel_m": 20,
                  "validation_pixel_m": 30, "regularization": .10, "block_m": BLOCK_METRES, "buffer_m": VALIDATION_BUFFER_METRES,
                  "min_train_per_class": 25, "minimum_class_score": MIN_CLASS_SCORE, "minimum_score_margin": MIN_CLASS_MARGIN,
                  "brightness_cutoff": BRIGHTNESS_DARK, "minimum_reference_30m_support": .80,
                  "minimum_30m_class_share": .75, "screening_reference_and_prediction_min_n": 30,
                  "screening_min_precision_and_recall": .60, "folds": folds},
        "phase_method": {"archive_sample_months": [4, 10], "min_scene_count": MIN_PHASE_SCENES, "min_reference_cells": MIN_REFERENCE_CELLS,
                         "min_scene_cohort_fraction": MIN_PHASE_COVERAGE, "min_pair_cohort_fraction": MIN_PHASE_OVERLAP,
                         "min_curve_amplitude_pp": MIN_PHASE_RANGE, "max_phase_gap": MAX_PHASE_GAP, "max_guard_day_gap": MAX_DAY_GAP,
                         "reference": "距设计核心 150 m 以上；2021 和 2025 Landsat 年度地类与 2021 WorldCover 宽类别一致",
                         "normalization": "逐景 SNAP FCOVER 中位数，用前后各一景且间隔不超过 28 天做中值平滑；按年内 P10–P90 归一化，分上升、高绿和回落阶段",
                         "max_smooth_neighbour_days": MAX_SMOOTH_NEIGHBOUR_DAYS},
    }
    write_json(output / "study.json", manifest, compact=True)
    return manifest


def handle_get(root, action, params):
    output = root / REL
    study = read_json(output / "study.json")
    if action == "phenology":
        return study
    if action == "phenology/south.csv":
        from assessment_report import ReportDocument
        return ReportDocument((output/"south_604.csv").read_bytes(),"text/csv; charset=utf-8")
    if action == "phenology/transfer.svg":
        from assessment_report import ReportDocument
        return ReportDocument((output/"transfer_2025.svg").read_bytes(),"image/svg+xml")
    if action in ("phenology/transfer.csv","phenology/transfer.tif"):
        from assessment_report import ReportDocument
        suffix = action.rsplit(".",1)[1]
        return ReportDocument((output / ("transfer_2025."+suffix)).read_bytes(),
                              "image/tiff" if suffix=="tif" else "text/csv; charset=utf-8")
    item_id = params.get("map_id")
    if item_id not in {item["id"] for item in study["maps"]}:
        raise ValueError("请选择已发布的多季图层")
    if action == "phenology/map":
        return read_json(output / f"{item_id}.json")
    if action == "phenology/raster.tif":
        from assessment_report import ReportDocument
        return ReportDocument((output / f"{item_id}.tif").read_bytes(), "image/tiff")
    raise ValueError("未知多季分类入口")


if __name__ == "__main__":
    result = build()
    print(len(result["maps"]), "rasters", len(result["phase"]["comparisons"]), "phase comparisons")
