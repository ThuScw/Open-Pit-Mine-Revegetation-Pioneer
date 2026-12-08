"""Verify the distributed West Open Pit evaluation on its normal local HTTP routes."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

import rasterio

from verify_v2 import DemoAPI, require, serve_demo
from version import VERSION

ROOT = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def verify(root=ROOT):
    data = root / "data" / "xilutian21"
    checks = {}
    imported = sorted(data.glob("imagery/data/imported/*/scene.json"))
    require(len(imported) >= 7, "七个指定时相的本地影像缺失")
    for path in imported:
        item = json.loads(path.read_text(encoding="utf8"))
        require(item["crop_sha256"] == digest(path.parent / "scene.tif"), "光谱堆栈校验失败")
        for band in item["bands"].values():
            require(band["sha256"] == digest(path.parent / band["file"]), "原生波段校验失败")
    checks["verified_native_imports"] = len(imported)
    with tempfile.TemporaryDirectory() as state, serve_demo(root, Path(state)) as port:
        api = DemoAPI(port)
        snapshot = api.get("/api/snapshot")
        require(snapshot["version"] == VERSION, "运行版本错误")
        result = api.get("/api/v21/assessment")
        features = api.get("/api/v21/zones")["features"]
        refs = api.get("/api/v21/references")
        for name, checksum in refs["sha256"].items():
            require(checksum == digest(data / name), "外部参照数据校验失败")
        with rasterio.open(data / "canopy_structure.tif") as canopy:
            require(canopy.count == 3 and canopy.res == (10, 10), "树冠结构网格错误")
            shares = canopy.read(2, masked=True)
            require(0 <= shares.min() <= shares.max() <= 1, "高冠层占比越界")
        by_id = {f["properties"]["id"]: f["properties"] for f in features}
        zones = result["zones"]
        require(len(by_id) == 8 and set(by_id) == {z["id"] for z in zones}, "工程分区索引不一致")
        eligible = []
        for z in zones:
            prop = by_id[z["id"]]
            require(prop["eligible"] == z["eligible"], "可评估状态不一致")
            if not z["eligible"]:
                require(not z["observations"] and not z["comparisons"], "不确定分区被计入评估")
                continue
            eligible.append(z)
            require(abs(z["analysis_area_ha"] - prop["core_area_ha"]) < .06, "内缩核心面积不一致")
            require(bool(z["observations"]), "可评估分区缺少观测")
            for pair in z["comparisons"]:
                require(pair["quality"]["common_fraction"] >= .8 and pair["day_of_year_gap"] <= 15,
                        "同期比较未满足质量约束")
        require(len(eligible) == 5, "可评估分区数量有误")
        checks["zones"] = len(zones)
        checks["evaluated_zones"] = len(eligible)
        checks["overpasses"] = len(result["scenes"])
        checks["seasonal_pairs"] = sum(len(z["comparisons"]) for z in eligible)
        for item in result["maps"]:
            grid = api.get("/api/v21/" + item["url"])
            require(len(grid["values"]) == grid["height"] and all(len(r) == grid["width"] for r in grid["values"]),
                    "图层行列数与数据不一致")
            require(grid["resolution_m"] == item["resolution_m"] and grid["corners"][0] == grid["corners"][-1],
                    "图层几何或分辨率不一致")
        checks["map_layers"] = len(result["maps"])
        for route in ("change", "strata"):
            require(api.get("/api/v21/" + route)["type"] == "FeatureCollection", "斑块导出错误")
        models = result["validation"]["models"]
        require(set(("v2_fixed_fvc", "tuned_ndvi", "summer_spectral", "seasonal_spectral")) <= models.keys(),
                "缺少新旧方法的共同样本检验")
        counts = {model["design_core"]["n_pixels"] for model in models.values()}
        require(len(counts) == 1 and min(counts) > 0, "各模型验证样本不一致")
        checks["validation_pixels"] = min(counts)
        checks["reference_sensor_pairs"] = models["summer_spectral"]["design_core"]["independent_sensor_structure"]["n_pixels"]
        require(checks["reference_sensor_pairs"] > 0, "未读入独立传感器的历史冠层结构参照")
        cover = api.get("/api/v21/fcover")
        cover_sources = json.loads((data / "fcover/source_manifest.json").read_text(encoding="utf8"))
        from xilutian_fcover import Fcover
        for name, expected in cover_sources["official_auxdata_sha256"].items():
            require(digest(data / "fcover" / name) == expected, "覆盖度模型原始资料哈希不一致")
        for name, record in cover_sources["inputs"].items():
            require(digest(data / "fcover" / record["file"]) == record["sha256"], f"逐景角度不一致 {name}")
        for model_id in cover["model_verification"]:
            verified = Fcover(data / "fcover/official_auxdata" / model_id).verify()
            require(verified["scalar_cases"] > 0, "覆盖度模型运行检验失败")
        observations = cover["observations"]
        require(len(observations) == len(imported), "覆盖度反演过境数不一致")
        for observation in observations:
            path = data / "fcover" / observation["raster"]
            require(observation["raster_sha256"] == digest(path), "覆盖度栅格校验失败")
            require(len(observation["corners_wgs84"]) >= 4, "覆盖度图层缺少坐标")
            with rasterio.open(path) as src:
                require(src.count == 4 and src.res == (10, 10), "覆盖度栅格波段或分辨率错误")
                estimates = src.read(1, masked=True)
                require(estimates.count() > 0 and 0 <= estimates.min() <= estimates.max() <= 100,
                        "覆盖度范围超界")
            for z in eligible:
                r = observation["zones"][z["id"]]
                require(r["paired_pixels"] <= r["clear_source_pixels"] <= r["pixels"], "覆盖度配对支持错误")
        checks["fcover_passes"] = len(observations)
        blind = json.loads((data / "figure_reference_comparison.json").read_text(encoding="utf8"))
        require(blind["published_layer"]["sha256"] == digest(data / "maps/spectral_strata_2021.json"),
                "盲核所用图层版本不一致")
    return {"version": VERSION, "product_series": "2.1", "passed": True, "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = json.dumps(verify(), ensure_ascii=False, indent=2) + "\n"
    if args.json:
        args.json.write_text(report, encoding="utf8")
    print(report)
