"""Rebuild the blinded EIA figure review, with an optional review sheet.

This step uses the PDF and its figure registration only. The sample labels
were fixed before any 2.0 or 2.1 estimates were opened.
"""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from math import ceil, floor
from pathlib import Path

import fitz
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely.geometry import Polygon, box

from extract_xilutian_design_zones import APP, PDF_PATH


DATA = APP / "data/xilutian21"
PAGE = 77
HALF_WIDTH = 15

# Each row follows the same west-to-east systematic grid. A null class marks
# a chip whose 31-pixel window cannot support a visual dominant-cover label.
LABELS = (
    ((None, "铁路、树带和建筑混合"), (0, "连续铁路道砟及裸地"),
     (None, "小建筑及庭院树冠混合"), (0, "连续浅色裸土及作业痕迹"),
     (0, "连续屋面和硬化场坪"), (None, "建筑、庭院树冠混合"),
     (None, "建筑间树冠及阴影混合"), (None, "成排建筑及绿带混合")),
    ((None, "建筑、道路和零散树冠混合"), (None, "红色矿坑范围线覆盖"),
     (0, "灰褐色裸露台阶及工道"), (0, "浅褐连续作业面，无明显植被纹理"),
     (0, "裸露平台、工道，蓝色图例标注在窗外"),
     (0, "浅灰褐连续裸露台阶"), (0, "灰色连续开挖台阶，岩土裸露为主"),
     (None, "近红色范围线，工道和坡缘混合")),
    ((0, "土质坡面与土路，窗中无明显树草"), (None, "绿色治理范围着色覆盖"),
     (None, "裸台阶与暗部交界"), (None, "台阶与暗坡交界"),
     (None, "深色区域，水面、煤面或阴影难分"), (None, "暗面均匀，缺少水体判读依据"),
     (None, "矿坑暗坡，岩土和植被难分"), (None, "近绿色治理范围线及窄台阶")),
    ((None, "绿色治理范围着色覆盖"), (None, "绿色治理范围线覆盖"),
     (None, "深色台阶，岩土和植被难分"), (None, "施工路与暗坡混合"),
     (None, "暗坡表面纹理不足"), (None, "绿黑坡面与浅色台阶混合"),
     (1, "深绿色连续团簇状坡面植被；下侧窄台阶可见"),
     (1, "细颗粒状成片冠层纹理，外围为窄台阶")),
    ((None, "黄色沉淀池标注覆盖"), (None, "浅色台阶与暗坡混合"),
     (None, "绿色治理范围着色覆盖"), (None, "绿色治理范围着色覆盖"),
     (None, "绿色治理范围着色覆盖"), (None, "红色矿坑范围线覆盖"),
     (0, "建筑屋面和浅色工场，无连续树冠"), (None, "绿色治理范围着色覆盖")),
    ((None, "被图例遮挡"), (None, "建筑、植被及道路混合"),
     (None, "裸土与低植被混合，边界不清"), (None, "暗色灌木斑与浅色裸露坡面混合"),
     (0, "连续工业屋面和硬质场坪"), (None, "建筑、道路及零散树冠混合"),
     (None, "疑似湿地、道路及植被镶嵌"), (None, "绿色治理范围线覆盖")),
)


def record_samples(geometry):
    affine = geometry["figure_pixel_to_reference_pixel_affine"]
    west, _, _, north = geometry["reference_bounds_utm"]
    to_world = Transformer.from_crs(32651, 4326, always_xy=True)

    def transform(x, y):
        col, row = (a*x + b*y + c for a, b, c in affine)
        e = west + 10 * (col + .5)
        n = north - 10 * (row + .5)
        return [round(e, 3), round(n, 3)]

    samples = []
    for row, labels in enumerate(LABELS):
        y = 122 + 156 * row
        for col, (label, reason) in enumerate(labels):
            x = 143 + 240 * col
            e, n = transform(x, y)
            # Included pixel centers x±15, y±15 occupy this half-open support.
            half = HALF_WIDTH + .5
            xmin, ymin, xmax, ymax = (x-half, y-half, x+half, y+half)
            ring = [(xmin,ymin),(xmin,ymax),(xmax,ymax),(xmax,ymin),(xmin,ymin)]
            samples.append({
                "id": f"{row+1}{chr(65+col)}", "figure_pixel_center": [x, y],
                "figure_pixel_bbox": [xmin, ymin, xmax, ymax], "utm51n_m": [e, n],
                "coordinate_lon_lat": [round(v, 8) for v in to_world.transform(e, n)],
                "chip_ring_utm51n_m": [transform(*point) for point in ring],
                "visual_class": {0: "dominant_nonvegetation", 1: "dominant_vegetation"}.get(label),
                "certainty": "medium" if label == 1 else "high" if label == 0 else "excluded",
                "limitation_or_visual_evidence": reason,
            })
    return samples


def render_sheet(image, samples, path):
    sheet = Image.new("RGB", (160*8, 160*6), "#202020")
    for index, sample in enumerate(samples):
        x, y = sample["figure_pixel_center"]
        crop = image.crop((x-39,y-39,x+40,y+40)).resize((158,158), Image.Resampling.NEAREST)
        drawer = ImageDraw.Draw(crop)
        drawer.rectangle((48,48,109,109), outline="#ffb100")
        drawer.text((3,2), sample["id"], fill="white", stroke_width=1, stroke_fill="black")
        sheet.paste(crop, (index%8*160, index//8*160))
    sheet.save(path)


def published_coverage(samples, layer_path, review_digest):
    raw_layer = layer_path.read_bytes()
    layer = json.loads(raw_layer)
    dx, rx, west, ry, dy, north = layer["transform"]
    if layer["crs"] != "EPSG:32651" or dx != 20 or dy != -20 or rx != 0 or ry != 0:
        raise ValueError("Comparison requires the published 20 m UTM zone 51N grid")
    values = layer["values"]
    rows = len(values)
    cols = len(values[0])
    fractions = {}
    for sample in samples:
        chip = Polygon(sample["chip_ring_utm51n_m"])
        xmin, ymin, xmax, ymax = chip.bounds
        start_col = max(0, floor((xmin - west) / dx))
        stop_col = min(cols, ceil((xmax - west) / dx))
        start_row = max(0, floor((ymax - north) / dy))
        stop_row = min(rows, ceil((ymin - north) / dy))
        published_area = 0.
        for row in range(start_row, stop_row):
            for col in range(start_col, stop_col):
                if values[row][col] is None:
                    continue
                x, y = west + dx * col, north + dy * row
                pixel = box(x, y + dy, x + dx, y)
                published_area += chip.intersection(pixel).area
        fractions[sample["id"]] = published_area / chip.area
    labelled = [sample for sample in samples if sample["visual_class"] is not None]
    common = [sample["id"] for sample in labelled if fractions[sample["id"]] >= .8]
    return {
        "source_review_sha256": review_digest,
        "published_layer": {"id": layer["id"], "date": layer["date"], "scene_id": layer["scene_id"],
                            "sha256": sha256(raw_layer).hexdigest(), "resolution_m": layer["resolution_m"]},
        "protocol": {
            "interpretation": "仅核对附图5目视类别与同位置正式发布遥感图；图件拍摄日期未知，只能作为辅助一致性。",
            "candidate_v2_1": "2021盛夏20米空间留出光谱分层图，代码4表示未定；有效发布范围核对包含未定像元。",
            "baseline_v2_0": "配对成立时使用同一过境同一20米格网的固定NDVI端点FVC，FVC≥0.5归入植被。",
            "minimum_published_chip_area_fraction": .8,
            "comparison_requires": "同一固定图件窗口已盲标，并有足够面积落在发布格网内，才进入同足迹、同过境的两版比较。",
        },
        "counts": {"fixed_chips": len(samples), "visually_labelled_chips": len(labelled),
                   "any_published_overlap": sum(value > 0 for value in fractions.values()),
                   "labelled_with_any_published_overlap": sum(fractions[s["id"]] > 0 for s in labelled),
                   "labelled_with_sufficient_published_overlap": len(common)},
        "status": "no_common_labelled_coverage" if not common else "coverage_only",
        "paired_result": None,
        "finding": "盲标窗口与正式发布面无可比覆盖；未取2.0像元或开展额外外推。"
                   if not common else "有盲标窗口进入共同覆盖，尚需按同一过境提取2.0像元。",
        "eligible_chip_ids": common,
        "coverage_by_chip": [{"id": sample["id"], "visual_class": sample["visual_class"],
                              "published_chip_area_fraction": round(fractions[sample["id"]], 5)}
                             for sample in samples],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=PDF_PATH)
    parser.add_argument("--metadata", type=Path, default=DATA / "design_zones_metadata.json")
    parser.add_argument("--output", type=Path, default=DATA / "figure_reference_review.json")
    parser.add_argument("--review-sheet", type=Path)
    parser.add_argument("--coverage-output", type=Path,
                        help="Also diagnose coverage of the published spectral layer after the blinded review")
    parser.add_argument("--published-layer", type=Path, default=DATA / "maps/spectral_strata_2021.json")
    args = parser.parse_args()
    metadata = json.loads(args.metadata.read_text(encoding="utf-8"))
    with fitz.open(args.pdf) as doc:
        figure = doc[PAGE - 1]
        xref = figure.get_images()[0][0]
        raster = doc.extract_image(xref)["image"]
    digest = sha256(raster).hexdigest()
    if digest != metadata["geometry"]["figure_embedded_image_sha256"]:
        raise ValueError("The figure has changed since spatial registration and visual review")
    samples = record_samples(metadata["geometry"])
    output = {
        "source_document": {"name": "抚顺矿坑生态修复工程-环境影响报告表（报批稿）",
                            "edition_date": "2024-09", "sha256": metadata["source"]["sha256"]},
        "source_figure": {"name": "附图5 施工平面布置图", "pdf_page": PAGE, "printed_page": 75,
                          "raster_size_px": [2048, 1180], "raster_sha256": digest, "declared_scale_bar_m": 500,
                          "legend": "工程符号图例；底图无地类图例、影像日期或数据来源", "image_date": None,
                          "image_provider": None, "confirmed_independent_source": None},
        "other_evidence_reviewed": [
            {"pdf_page": 75, "finding": "附图3为区域植被型组图，约1:215365，2千米标尺。矿坑标记落在单一橙色栽培植被图斑，未显示坑内地类差异或数据年份。"},
            {"pdf_page": 76, "finding": "附图4有1千米标尺，地形细节和附图5底图相同，只能互查制图内容。"},
            {"pdf_pages": [48, 49, 50, 51], "finding": "西端帮（28-5）、一号道路、北帮、南帮的现状照片确认当地既有裸露岩土和植被镶嵌。图中缺少可定位的拍摄点和拍摄日。"},
        ],
        "sampling": {
            "blind_to_both_models": True, "fixed_grid_dimensions": [8, 6],
            "start_pixel_xy": [143, 122], "step_px": [240, 156], "chip_size_px": [31, 31],
            "pixel_origin": "内嵌栅格左上像素中心为(0,0)，x向右，y向下",
            "reference_scale_m_per_px": metadata["geometry"]["reference_scale_m_per_figure_px"],
            "figure_registration_uncertainty_m": metadata["geometry"]["spatial_uncertainty_m"],
            "inclusion": "格点预先固定，目视识别窗口内占明显多数的裸土、岩石、硬质表面或连续绿色植被；遮挡、混合、阴影或来源不明暗部不赋类。保留全部格点以便复核。",
            "uncertainty": "图件日期未知且非同期样方；裸露面可能已绿化，暗坡可能有阴影。植被标签仅是图上冠层纹理判读，可信度中等；空间配准使用S2真彩影像，仅校对位置。",
            "use": "辅助地类一致性；无法据此计算覆盖度精度、复垦面积误差、类别精度或方法优越性。",
        },
        "counts": {"candidates": len(samples), "vegetation": sum(s["visual_class"] == "dominant_vegetation" for s in samples),
                   "nonvegetation": sum(s["visual_class"] == "dominant_nonvegetation" for s in samples),
                   "excluded": sum(s["visual_class"] is None for s in samples)},
        "samples": samples,
    }
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.review_sheet:
        render_sheet(Image.open(BytesIO(raster)).convert("RGB"), samples, args.review_sheet)
    if args.coverage_output:
        coverage = published_coverage(samples, args.published_layer, sha256(args.output.read_bytes()).hexdigest())
        args.coverage_output.write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
