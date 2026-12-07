"""Rebuild the Xilutian figure reference and separately audit appendix coordinates.

Run from the source checkout with Python, PyMuPDF, OpenCV, NumPy, pyproj and
Shapely. The default inputs are the local EIA and the bundled Sentinel-2 texture.
"""

import argparse
from hashlib import sha256
from itertools import combinations
import json
from math import ceil
from pathlib import Path
import re

import cv2
import fitz
import numpy as np
from pyproj import Transformer
from shapely.geometry import MultiPolygon, Point, Polygon, box, mapping
from shapely.geometry.polygon import orient
from shapely.ops import transform, unary_union
from shapely.validation import explain_validity


APP = Path(__file__).resolve().parents[1]
PROJECT = APP.parent
PDF_PATH = PROJECT / "参考资料/抚顺矿坑生态修复工程-环境影响报告表.pdf"
if not PDF_PATH.is_file():
    PDF_PATH = APP / "docs/抚顺矿坑生态修复工程-环境影响报告表.pdf"
REF_PATH = APP / "web/assets/mine_truecolour.png"
REF_BOUNDS = (569700, 4631240, 576400, 4634660)
FIGURE_PAGE = 77
CENTER_PAGE = 20
AREA_PAGE = 24
ARCHIVE_FOOTPRINT = (569690, 4631220, 576420, 4634670)

# Vertices read from the center of the cyan governance outline in the 2048 ×
# 1180 embedded raster, before callout overlays. The south outline is continued
# across its two intersections with the red mine perimeter.
ZONES = (
    ("west-28-5", "西端帮（28-5）生态修复亚区", "west-end",
     23.3218, (123.86153698, 41.84255094),
     [(509,316),(451,318),(419,324),(377,353),(359,423),(351,446),(328,547),
      (297,647),(300,671),(308,695),(329,705),(334,695),(341,641),(377,561),
      (385,522),(401,478),(412,433),(431,387)]),
    ("road-w1200-e100", "1号公路W1200-E100生态修复亚区", "west-end",
     4.3914, (123.86861801, 41.83673194),
     [(590,689),(587,684),(584,684),(584,693),(577,701),(504,726),(475,726),
      (434,754),(441,757),(481,745),(578,707),(590,699)]),
    ("west-conservation", "西端帮保护保育亚区", "west-end",
     21.3694, (123.85522842, 41.84322233),
     [(208,392),(200,405),(190,408),(185,414),(169,451),(148,491),(143,551),
      (143,617),(155,662),(179,703),(199,718),(224,724),(236,725),(244,715),
      (221,692),(202,669),(202,640),(207,612),(210,553),(220,497),(234,447),
      (242,395)]),
    ("repair-works", "运修厂辅助再生亚区", "west-end",
     17.8295, (123.85522842, 41.84322233),
     [(202,316),(161,308),(152,319),(138,325),(137,332),(123,347),(83,366),
      (58,387),(45,404),(31,409),(30,417),(39,428),(41,439),(49,434),
      (72,416),(116,369),(154,341),(171,332),(201,321)]),
    ("north-w200-e2000", "北帮W200-E2000生态修复区", "north",
     3.2110, (123.89865875, 41.85044732),
     [(1115,237),(1184,230),(1269,230),(1344,224),(1419,210),(1508,201),
      (1514,202),(1511,218),(1504,223),(1484,228),(1438,231),(1358,241),
      (1151,252),(1115,252),(1113,245)]),
    ("east-end", "东端帮生态修复区", "east",
     10.1123, (123.91797066, 41.84354204),
     [(1852,399),(1830,405),(1836,417),(1835,463),(1825,487),(1806,517),
      (1780,541),(1756,554),(1679,577),(1672,582),(1769,571),(1803,571),
      (1825,561),(1852,532),(1862,509),(1863,444)]),
    ("south-w500-e3000", "南帮W500-E3000生态修复区", "south",
     88.1840, (123.89050484, 41.83369434),
     [(541,818),(636,708),(718,692),(795,695),(919,708),(971,701),(1084,670),
      (1153,676),(1210,689),(1264,733),(1248,753),(1181,755),(1188,791),
      (1187,819),(1181,836),(1097,855),(1054,846),(1003,879),(980,881),
      (951,895),(899,898),(901,871),(870,827),(675,829),(604,825)]),
    ("service-yard", "服务厂保护保育区", "service",
     31.5806, (123.91762733, 41.83574074),
     [(1693,678),(1697,703),(1692,715),(1687,717),(1660,720),(1654,723),
      (1683,774),(1701,769),(1713,762),(1716,751),(1710,736),(1718,725),
      (1766,730),(1790,735),(1796,756),(1788,785),(1774,869),(1775,892),
      (1798,901),(1825,900),(1866,874),(1916,791),(1943,752),(1942,748),
      (1907,749),(1898,745),(1895,720),(1898,698),(1819,693),(1757,682)]),
)

DESIGN = (
    {"modes": ["生态重建"], "planting_ha": 20.4230, "ancillary_ha": 2.8988,
     "planned_vegetation": "刺槐80831株、皂角644株，水曲柳、桃叶卫矛、云杉、糖槭等行道树2272株",
     "pages": [21, 27, 37, 48]},
    {"modes": ["生态重建"], "planned_vegetation": "紫穗槐12635株、丁香958株；另有道路、沟渠等配套工程",
     "pages": [21, 25, 27, 28, 49]},
    {"modes": ["保护保育"], "tending_ha": 21.3679, "planned_vegetation": "已有林地抚育",
     "pages": [22, 25, 28, 49]},
    {"modes": ["辅助再生"], "tending_ha": 17.8107, "planned_vegetation": "已有林地抚育；另有沟渠工程",
     "pages": [22, 28, 49]},
    {"modes": ["辅助再生", "生态重建"], "planned_vegetation": "乔木11777株、灌木2493株",
     "subareas_without_geometry": [
         "A01、A02回填斜坡；C01房地产斜坡；C02—C06房地产平台（辅助再生）",
         "A1、A2回填斜坡（生态重建、林地方向；编号写法与A01、A02并存）"],
     "source_conflict": "表2-4列为辅助再生、保护保育，表2-2细分另列生态重建",
     "pages": [22, 25, 28, 49]},
    {"modes": ["生态重建", "保护保育"], "tending_ha": 4.9663,
     "planned_vegetation": "直播草籽257千克、已有林地抚育",
     "subareas_without_geometry": ["A01、A02草籽区（生态重建）", "FY区（保护保育）"],
     "source_conflict": "表2-4列为保护保育，表2-2细分另列草籽区生态重建",
     "pages": [22, 25, 28, 50]},
    {"modes": ["生态重建", "辅助再生", "保护保育"], "tending_ha": 72.4408,
     "planned_vegetation": "乔木47226株、灌木20085株、已有林地抚育",
     "subareas_without_geometry": ["七八亚区斜坡", "西风扇亚区", "林地抚育区"],
     "pages": [22, 24, 25, 29, 50]},
    {"modes": ["保护保育"], "tending_ha": 31.5806,
     "planned_vegetation": "已有中、幼林抚育（修枝、割灌除草）",
     "source_conflict": "表2-4另列辅助再生，表2-2和表2-5将工程写为已有林地抚育",
     "pages": [22, 25, 29, 51]},
)

# Withheld image chips cover stable roads, housing blocks and industrial yards.
# The training grid excludes every chip within 95 source pixels in both axes.
HOLDOUT = (
    (240,97), (530,112), (763,80), (1093,110), (1339,102), (1580,120),
    (1765,153), (232,211), (655,165), (1055,213), (1510,241), (172,323),
    (126,785), (320,776), (850,785), (1135,880), (1354,873), (1550,840),
    (1800,803),
)


def text_page(document, number):
    return document[number - 1].get_text(sort=True)


def appendix_tables(document):
    tables = []
    row_pattern = re.compile(r"^\s*(\d+)\s+(J\d+)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*$")
    for page in range(87, 94):
        for line in text_page(document, page).splitlines():
            title = re.match(r"^\s*附表(\d)\s+(.+)$", line)
            if title:
                tables.append({"appendix": int(title[1]), "name_as_printed": title[2], "rows": []})
                continue
            row = row_pattern.match(line)
            if row:
                tables[-1]["rows"].append({"page": page, "order": int(row[1]), "point": row[2],
                                          "x_northing_as_printed": row[3], "y_easting_as_printed": row[4]})
    expected_counts = (10, 26, 28, 15, 10, 50, 36, 36)
    if [(t["appendix"], len(t["rows"])) for t in tables] != list(enumerate(expected_counts, 1)):
        raise ValueError("Unexpected appendix layout or row count")
    return tables


def high_pass(image):
    luminance = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.GaussianBlur(luminance, (0, 0), .6) - cv2.GaussianBlur(luminance, (0, 0), 3)


def match_chips(image, reference, affine, centers, search):
    radius = 13
    height, width = reference.shape
    warped = high_pass(cv2.warpAffine(image, affine, (width, height), flags=cv2.INTER_AREA))
    matches = []
    for u, v in centers:
        x, y = np.round(affine @ (u, v, 1)).astype(int)
        margin = radius + search
        if not (margin <= x < width - margin and margin <= y < height - margin):
            continue
        chip = warped[y-radius:y+radius+1, x-radius:x+radius+1]
        window = reference[y-margin:y+margin+1, x-margin:x+margin+1]
        response = cv2.matchTemplate(window, chip, cv2.TM_CCOEFF_NORMED)
        _, score, _, (col, row) = cv2.minMaxLoc(response)
        # Reject repetitive patterns where a separated peak is nearly as strong.
        response[max(0,row-3):row+4, max(0,col-3):col+4] = -1
        separation = score - float(response.max())
        matches.append((u, v, x+col-search, y+row-search, score, separation))
    return np.asarray(matches)


def register(image, ref):
    reference = high_pass(ref)
    centers = [(u, v) for v in (60,115,175,260,335,395,790,880,975)
               for u in range(85,1870,60) if u > 350 or v < 800]
    centers = [(u, v) for u, v in centers
               if all(abs(u-hx) >= 95 or abs(v-hy) >= 95 for hx, hy in HOLDOUT)]
    affine = np.array([[.335, 0, 53.], [0, .300, 40.]])
    cv2.setRNGSeed(123)
    for iteration in range(5):
        all_pairs = match_chips(image, reference, affine, centers, 26 if iteration == 0 else 13)
        pairs = all_pairs[all_pairs[:, 4] >= .30]
        if len(pairs) < 20:
            raise ValueError(f"Too few candidate image matches: {len(pairs)}")
        affine, inliers = cv2.estimateAffine2D(np.ascontiguousarray(pairs[:, :2]),
                                               np.ascontiguousarray(pairs[:, 2:4]),
                                               ransacReprojThreshold=3, maxIters=2000,
                                               confidence=.999, refineIters=20)
        if affine is None or inliers.sum() < 20:
            raise ValueError("Too few local matches to register the figure")

    withheld = match_chips(image, reference, affine, HOLDOUT, 8)
    accepted = withheld[(withheld[:,4] >= .42) & (withheld[:,5] >= .06)]
    if len(accepted) < 8:
        raise ValueError("Too few independently located holdout image chips")
    errors_m = np.linalg.norm(accepted[:, :2] @ affine[:, :2].T + affine[:, 2] - accepted[:, 2:4], axis=1) * 10
    rmse = float(np.sqrt(np.mean(errors_m**2)))
    if rmse > 20:
        raise ValueError(f"Holdout residual too large: {rmse:.1f} m")
    # Round upward after allowing one 10 m pixel for edge interpretation and
    # local differences between the basemap image and Sentinel-2 texture.
    uncertainty = max(20, 10 * ceil((float(np.quantile(errors_m, .95)) + 10) / 10))
    return affine, uncertainty, {
        "fit_inliers": int(inliers.sum()),
        "fit_candidate_matches": len(pairs),
        "held_out_chip_candidates": len(HOLDOUT),
        "held_out_chip_matched": len(accepted),
        "held_out_rmse_m": round(rmse, 2),
        "held_out_p95_m": round(float(np.quantile(errors_m, .95)), 2),
        "held_out_max_m": round(float(errors_m.max()), 2),
        "held_out_matches": [{"figure_xy": chip[:2].astype(int).tolist(),
                              "sentinel2_col_row": chip[2:4].astype(int).tolist(),
                              "correlation": round(float(chip[4]), 3), "residual_m": round(float(error), 2)}
                             for chip, error in zip(accepted, errors_m)],
    }


def xy_to_map(uv, affine):
    px, py = affine @ (*uv, 1)
    return REF_BOUNDS[0] + 10 * (px + .5), REF_BOUNDS[3] - 10 * (py + .5)


def area_ha(geometry):
    return round(geometry.area / 10000, 4)


def lon_lat(geometry, converter):
    if geometry.geom_type == "Polygon":
        geometry = orient(geometry, sign=1.0)
    elif geometry.geom_type == "MultiPolygon":
        geometry = MultiPolygon([orient(part, sign=1.0) for part in geometry.geoms])
    return mapping(transform(converter.transform, geometry))


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def audit_appendix(tables, figure_zones, centers, to_wgs):
    candidates = {code: Transformer.from_crs(code, 32651, always_xy=True)
                  for code in (4550, 2438, 2386, 32651)}
    appendix_polygons = {}
    for zone, entry in zip(ZONES, tables):
        identifier, _, _, area, _, _ = zone
        entry["related_figure_zone_id"] = identifier
        coords = [(float(row["y_easting_as_printed"]), float(row["x_northing_as_printed"])) for row in entry["rows"]]
        entry["source_ring_closed"] = coords[0] == coords[-1]
        expected = list(range(1, len(coords) + 1))
        if entry["source_ring_closed"]:
            expected = list(range(1, len(coords))) + [1]
        if [row["order"] for row in entry["rows"]] != expected:
            raise ValueError(f"Appendix {entry['appendix']} has unexpected point numbering")
        polygon = Polygon(coords)
        entry["closure_test"] = explain_validity(polygon)
        entry["design_area_ha"] = area
        entry["eligible"] = False
        if not polygon.is_valid or not entry["source_ring_closed"]:
            entry["supplied_polygon_area_ha"] = None
            entry["interpretation"] = "原表无闭合点，直连首尾造成自交"
            continue
        entry["supplied_polygon_area_ha"] = area_ha(polygon)
        entry["fraction_of_design_area"] = round(polygon.area / 10000 / area, 5)
        entry["projected_candidates"] = {}
        for code, candidate in candidates.items():
            projected = transform(candidate.transform, polygon)
            center = projected.centroid
            overlap = projected.intersection(figure_zones[identifier]).area / projected.area
            entry["projected_candidates"][f"EPSG:{code}"] = {
                "centroid_lon_lat": list(to_wgs.transform(center.x, center.y)),
                "to_report_center_m": round(center.distance(centers[identifier]), 2),
                "to_figure_polygon_m": round(projected.distance(figure_zones[identifier]), 2),
                "inside_matching_figure_fraction": round(overlap, 5),
            }
            if code == 4550:
                appendix_polygons[identifier] = projected
        entry["interpretation"] = "闭合点列按候选投影核对；环评未载明源坐标系及点列覆盖程度"
    return [{"zone_ids": [a, b], "overlap_ha": area_ha(p.intersection(q))}
            for (a, p), (b, q) in combinations(appendix_polygons.items(), 2)
            if p.intersection(q).area > 0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=PDF_PATH)
    parser.add_argument("--reference", type=Path, default=REF_PATH)
    parser.add_argument("--output", type=Path, default=APP / "data/xilutian21")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    with fitz.open(args.pdf) as document:
        figure = document[FIGURE_PAGE - 1]
        figure_image, = figure.get_images()
        raster = document.extract_image(figure_image[0])["image"]
        appendices = appendix_tables(document)
        for _, _, _, planned_area, center, _ in ZONES:
            if f"{planned_area:.4f}" not in text_page(document, AREA_PAGE):
                raise ValueError("Design area is absent from the cited table")
            if not all(f"{value:.8f}" in text_page(document, CENTER_PAGE) for value in center):
                raise ValueError("Center coordinates are absent from the cited table")

    image = cv2.imdecode(np.frombuffer(raster, dtype=np.uint8), cv2.IMREAD_COLOR)
    ref = cv2.imdecode(np.frombuffer(args.reference.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image.shape[:2] != (1180, 2048) or ref.shape[:2] != (342, 670):
        raise ValueError("Unexpected reference or figure dimensions")
    affine, margin, residuals = register(image, ref)
    to_wgs = Transformer.from_crs(32651, 4326, always_xy=True)
    from_wgs = Transformer.from_crs(4326, 32651, always_xy=True)
    footprint = box(*ARCHIVE_FOOTPRINT)
    features = []
    centers = {}
    projected_zones = {}
    for (identifier, name, parent, area, center, ring), program, appendix in zip(ZONES, DESIGN, appendices):
        zone = Polygon([xy_to_map(point, affine) for point in ring])
        if not zone.is_valid:
            raise ValueError(f"Invalid reference polygon for {identifier}: {explain_validity(zone)}")
        projected_zones[identifier] = zone
        centers[identifier] = Point(from_wgs.transform(*center))
        core = zone.buffer(-margin)
        parts = core.geoms if core.geom_type == "MultiPolygon" else (core,)
        core = unary_union([part for part in parts if part.area >= 900])
        eligible = core.area >= 2500 and core.area / zone.area >= .15
        limitations = []
        if core.area < 2500:
            limitations.append(f"{margin}米内缩后参考核心不足0.25公顷")
        if core.area / zone.area < .15:
            limitations.append(f"{margin}米内缩后参考核心不足示意范围的15%")
        if centers[identifier].distance(zone) > margin:
            limitations.append("正文中心与附图参考范围不一致")
        properties = {
            "id": identifier, "name": name, "parent_id": parent, "area_ha": area,
            "geometry_area_ha": area_ha(zone), "source_page": FIGURE_PAGE,
            "reference_to_design_area_ratio": round(zone.area / 10000 / area, 4),
            "source_appendix": appendix["appendix"], "boundary_status": "figure_reference",
            "spatial_uncertainty_m": margin, "eligible": eligible, "acceptance_eligible": False,
            "analysis_geometry": lon_lat(core, to_wgs) if eligible else None,
            "spatial_limitations": limitations,
            "core_area_ha": area_ha(core), "reference_archive_fraction": round(footprint.intersection(zone).area / zone.area, 5),
            "core_archive_fraction": round(footprint.intersection(core).area / core.area, 5) if core.area else None,
            "report_center_lon_lat": center,
            "report_center_to_reference_m": round(centers[identifier].distance(zone), 2),
            "report_center_to_reference_centroid_m": round(centers[identifier].distance(zone.centroid), 2),
            "design": program,
        }
        features.append({"type": "Feature", "id": identifier, "properties": properties,
                         "geometry": lon_lat(zone, to_wgs)})

    overlaps = [{"zone_ids": [a, b], "overlap_ha": area_ha(p.intersection(q))}
                for (a, p), (b, q) in combinations(projected_zones.items(), 2)
                if p.intersection(q).area > 0]
    if overlaps:
        raise ValueError(f"Unexpected overlap in reference polygons: {overlaps}")
    appendix_overlaps = audit_appendix(appendices, projected_zones, centers, to_wgs)

    write_json(args.output / "design_zones.geojson", {"type": "FeatureCollection", "features": features})
    write_json(args.output / "design_zones_metadata.json", {
        "source": {
            "path": "参考资料/抚顺矿坑生态修复工程-环境影响报告表.pdf",
            "date": "2024-09", "edition": "报批稿", "sha256": sha256(args.pdf.read_bytes()).hexdigest(),
            "page_convention": "PDF中的物理页码，从1开始",
            "center_table_page": CENTER_PAGE, "design_area_page": AREA_PAGE,
            "reference_figure_page": FIGURE_PAGE, "reference_figure_printed_page": 75,
            "appendix_table_pages": [87, 88, 89, 90, 91, 92, 93],
            "maintenance_years": 3, "maintenance_source_page": 39,
            "planned_main_construction": ["2024-06", "2024-11"], "planned_acceptance": "2024-12",
            "schedule_source_page": 40, "general_acceptance_scope_ha": 200,
            "acceptance_scope_source_page": 71, "numeric_vegetation_coverage_target_pct": None,
        },
        "geometry": {
            "stored_coordinates": "WGS 84 longitude, latitude (GeoJSON)",
            "calculation_crs": "EPSG:32651", "archive_footprint_utm": ARCHIVE_FOOTPRINT,
            "archive_footprint_basis": "既有10米Sentinel-2导入裁剪范围；具体影像覆盖与质量需逐景计算",
            "digitization": "逐区追踪附图5栅格治理范围线中心；南帮跨红色矿坑线的两处断口按相邻线段续接",
            "registration_reference": "矿绿先锋2.0/web/assets/mine_truecolour.png",
            "reference_scene": "S2B_51TWG_20250711_1_L2A", "reference_bounds_utm": REF_BOUNDS,
            "reference_sha256": sha256(args.reference.read_bytes()).hexdigest(),
            "figure_embedded_image_sha256": sha256(raster).hexdigest(),
            "figure_pixel_to_reference_pixel_affine": affine.tolist(),
            "reference_scale_m_per_figure_px": round(10 * float(np.sqrt(abs(np.linalg.det(affine[:, :2])))), 4),
            "figure_printed_scale_m_per_px": round(500 / 190, 4),
            "registration": residuals,
            "spatial_uncertainty_m": margin,
            "spatial_uncertainty_basis": "留出影像匹配残差P95加10米后向上整至10米，最小20米；仅描述图件配准与描边尺度",
            "boundary_limit": "图件提供参考范围；测绘边界、施工实界、可绿化范围、子地块界线待原始设计图及竣工资料核对",
            "eligible_definition": "按定位不确定性内缩后，去除小于0.09公顷的碎块，核心至少0.25公顷且不少于参考面积的15%；仅可用于参考核心遥感统计，仍需逐景覆盖和质量检查",
            "area_ha_meaning": "环评分区设计修复面积，包含部分原林抚育及道路等配套工程",
            "geometry_area_ha_meaning": "附图5近似参考范围在UTM下的平面面积",
            "overlaps": overlaps,
            "zone_count": len(features), "eligible_count": sum(f["properties"]["eligible"] for f in features),
            "design_area_ha": round(sum(zone[3] for zone in ZONES), 4),
            "figure_reference_area_ha": area_ha(unary_union(list(projected_zones.values()))),
        },
        "parent_areas": [{"id": group, "name": name, "area_ha": area,
                          "child_ids": [zone[0] for zone in ZONES if zone[2] == group]}
                         for group, name, area in [
                             ("west-end", "西端帮总体生态修复区", 66.9121),
                             ("north", "北帮W200-E2000生态修复区", 3.2110),
                             ("east", "东端帮生态修复区", 10.1123),
                             ("south", "南帮W500-E3000生态修复区", 88.1840),
                             ("service", "服务厂保护保育区", 31.5806),
                         ]],
        "appendix_audit": {
            "file": "design_appendix_audit.json", "source_crs_confirmed": False,
            "inferred_axis_order": "x为北坐标，y为东坐标，单位米；转换调用使用东、北顺序",
            "basis": "表2-1中心与附图5参考范围独立比较；核对123°E中央经线常见候选投影",
            "finding": "附表2缺闭合点且直连自交；其他点组面积偏小并有明显错位。附表8与服务厂位置面积相近，坐标系及是否完整仍未核实。保留原始记录，不进入监测范围。",
            "candidate_4550_overlaps": appendix_overlaps,
        },
    })
    write_json(args.output / "design_appendix_audit.json", appendices)


if __name__ == "__main__":
    main()
