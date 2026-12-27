"""Verify the West Open Pit evaluation, observation and spatial review release offline."""
import argparse
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
import rasterio
import numpy as np

from verify_v2 import DemoAPI, require, serve_demo, write_report
from xilutian_fcover import sha
from remote23 import compiled_summary
from version import VERSION

ROOT = Path(__file__).resolve().parent
SOUTH = "south-w500-e3000"
WEST = "west-28-5"
SUMMER_PERIOD = "opt-summer_2021_2025"
RETIRED_ROUTES = (
    ("GET", "/api/pro/engineering/summary"), ("GET", "/api/pro/engineering/attachments"),
    ("POST", "/api/pro/engineering/units"), ("POST", "/api/pro/engineering/measurements"),
    ("POST", "/api/pro/engineering/import"), ("GET", "/api/tasks"), ("POST", "/api/tasks"),
    ("POST", "/api/tasks/verification-probe"), ("GET", "/api/events"), ("POST", "/api/events"),
    ("GET", "/api/pro/inspection/tasks"), ("POST", "/api/pro/inspection/tasks"),
    ("POST", "/api/pro/inspection/tasks/verification-probe"), ("GET", "/api/pro/inspection/effort"),
    ("POST", "/api/pro/inspection/effort"),
)
RETIRED_REPORT_FIELDS = {"ledger", "reconciliation", "restoration_rates", "phases", "phase_id",
                         "policy_evaluations", "engineering", "tasks"}


def require_evaluation_only(api):
    for method, route in RETIRED_ROUTES:
        with closing(HTTPConnection("127.0.0.1", api.port, timeout=30)) as conn:
            payload = b"{}" if method == "POST" else None
            headers = {"X-Ecology-Token": api.token, "Content-Type": "application/json"}
            conn.request(method, route, payload, headers)
            response = conn.getresponse()
            response.read()
            require(response.status in (404, 405, 410), f"退役的管理接口仍接受访问：{method} {route}")
    return len(RETIRED_ROUTES)


def check_field_observation(api):
    observation = {
        "sources": [{"id": "verify-field-source", "title": "发布验证用观测原表", "issuer": "离线验证",
                     "date": "2025-07-11", "document_version": "临时测试", "locator": "原表第1行",
                     "scope": "临时空间核验"}],
        "plots": [{"id": "verify-field-plot", "name": "发布验证用样方", "role": "mine", "zone_id": WEST,
                   "source_id": "verify-field-source", "geometry": {"type": "Point", "coordinates": [123.86161, 41.8425]},
                   "plot_area_m2": 100, "stratum": "客土坡脚", "location_error_m": 3}],
        "surveys": [{"id": "verify-field-survey", "plot_id": "verify-field-plot", "source_id": "verify-field-source",
                     "date": "2025-07-11", "season": "summer", "layer": "tree", "scope": "species", "species": "刺槐",
                     "method": "固定样方调查", "observer": "离线验证", "effective_area_m2": 100, "cover_pct": 35}],
    }
    api.request("POST", "/api/pro/field/import", {"records": observation})
    evidence = api.get("/api/pro/field/summary", zone_id=WEST)
    require(any(row["id"] == "verify-field-source" for row in evidence["sources"]), "观测来源未存档")
    require(any(row["id"] == "verify-field-plot" for row in evidence["plots"]), "样方位置未存档")
    result = next((row for row in evidence["observations"] if row["id"] == "verify-field-survey"), {})
    require(result.get("cover_pct") == 35 and result.get("source_id") == "verify-field-source",
            "盖度观测未从同一来源正确回读")
    report = api.get("/api/pro/report/summary", zone_id=WEST, period=SUMMER_PERIOD)
    require(any(row["id"] == "verify-field-survey" for row in report["field_observations"]),
            "已存档现场观测未进入对应分区评估")
    autumn = api.get("/api/pro/report/summary", zone_id=WEST)
    if autumn["before"] and min(autumn["before"]) > observation["surveys"][0]["date"]:
        require(all(row["id"] != "verify-field-survey" for row in autumn["field_observations"]),
                "当期报告混入其他时段的样方")
    return {"scope_id": WEST, "read_back": True, "reported": True}


def check_spatial_review(api, period_id):
    scope = {"zone_id": SOUTH, "period_id": period_id}
    layer = api.get("/api/pro/inspection/patches", **scope)
    occurrence = next(item["properties"] for item in layer["features"]
                      if item["properties"]["category"] == "decrease")
    base = "/api/pro/inspection/reviews"
    review = api.request("POST", base, {**scope, "occurrence_id": occurrence["occurrence_id"],
                                        "version_id": occurrence["version_id"]})
    route = base + "/" + review["id"]
    payload = {"version": review["version"], "action": "field_check", "date": "2025-07-23",
               "observer": "离线验证", "observation": "发布验收的模拟空间复核", "evidence": "临时复核原表",
               "conclusion": "uncertain"}
    api.request("POST", route, payload)
    saved = api.get(route)
    require(saved.get("occurrence_id") == occurrence["occurrence_id"], "空间复核与候选位置脱节")
    require(saved.get("version", 0) > review["version"], "空间复核现场观察无法回读")
    summary = api.get("/api/pro/inspection/summary", **scope)
    require(any(item["id"] == review["id"] for item in summary["reviews"]), "时段未保留最新复核记录")
    return {"period_id": period_id, "read_back": True}


def check_extension(root):
    ext = root / "data/remote23/extra"
    reports = sorted(ext.glob("*.json"))
    ledger = json.loads((root / "data/coverage/passes.json").read_text(encoding="utf8"))
    sources = {r["id"]: r for r in ledger if r["source"] == "s2"}
    inventory = json.loads((root / "data/xilutian21/assessment.json").read_text(encoding="utf8"))["scenes"]
    require(len(inventory) == len(sources) == sum(r["source"] == "s2" for r in ledger)
            and {s["item_id"] for s in inventory} == sources.keys(), "评估过境与卫星台账不一致")
    for scene in inventory:
        native = root / scene["path"]
        meta = json.loads(native.read_text(encoding="utf8"))
        product = scene["item_id"]
        record = sources[product]
        require(meta["item_id"] == product and meta["acquired_utc"] == record["utc"] == scene["acquired_utc"]
                and len(meta["bands"]) == 8, f"原生波段清单不符 {product}")
        for name, band in meta["bands"].items():
            require(sha(native.parent / band["file"]) == band["sha256"] == record["bands"]["native_" + name],
                    f"来源波段哈希不符 {product} {name}")
    products = set()
    for path in reports:
        row = json.loads(path.read_text(encoding="utf8"))
        day = row["acquired_utc"][:10]
        product = row["item_id"]
        require(product in sources and product not in products and sources[product]["utc"][:10] == day,
                f"盖度产品重复或日期不符 {product}")
        products.add(product)
        target = ext / row["raster"]
        require(sha(target) == row["raster_sha256"], f"盖度成品哈希不符 {day}")
        with rasterio.open(target) as r:
            require(r.count == 4 and r.res == (10, 10) and r.crs.to_epsg() == 32651, f"栅格网格不符 {day}")
            data = r.read(1, masked=True)
            require(not data.count() or (np.min(data) >= 0 and np.max(data) <= 100), f"盖度越界 {day}")
        if "native_record" in row:
            native = root / "data/remote23" / row["native_record"]
            require(sha(native) == row["native_record_sha256"], f"原生清单哈希不符 {day}")
            for band in json.loads(native.read_text(encoding="utf8"))["bands"].values():
                require(sha(native.parent / band["file"]) == band["sha256"], f"来源波段哈希不符 {day}")
        angles = row["angle_source"]
        require(sha(ext / angles["file"]) == angles["sha256"], f"角度元数据哈希不符 {day}")
    original = json.loads((root / "data/xilutian21/fcover/comparison.json").read_text(encoding="utf8"))
    for row in original["observations"]:
        require(row["item_id"] not in products, "覆盖产品重复计入了同一过境")
        products.add(row["item_id"])
    return products, sources


def verify(root=ROOT):
    products, inventory = check_extension(root)
    require(products == inventory.keys(), "盖度产品与研究归档过境不一致")
    days = {s["utc"][:10] for s in inventory.values()}
    cached = compiled_summary(root)
    require(cached and len(cached["scenes"]) == len(days) and {scene["date"] for scene in cached["scenes"]} == days,
            "离线首屏索引版本或过境数据不一致")
    catalog = json.loads((root / "data/inspection23/catalog.json").read_text(encoding="utf8"))
    index = json.loads((root/"data/inspection23"/catalog["comparison_index"]["path"]).read_text(encoding="utf8"))
    require(len(index) == len({p["period_id"] for p in index}) == catalog["comparison_index"]["count"],
            "全量日期对目录缺失或重复")
    occurrences = 0
    for r in catalog["periods"]:
        require(abs(r["analysis_ha"] - r["observed_ha"] - r["unsupported_ha"]) < .001, "面积未闭合")
        amounts = [r[key] for key in ("increase_candidate_ha", "decrease_candidate_ha", "other_observed_ha")]
        if r["status"] == "available":
            require(all(v is not None for v in amounts) and abs(r["observed_ha"] - sum(amounts)) < .001, "已观测分类面积未闭合")
        else:
            require(all(v is None for v in amounts), "观测不足的时段被写成了定量面积")
        path = root / "data/inspection23" / r["path"]
        product = json.loads(path.read_text(encoding="utf8"))
        attrs = [f["properties"] for f in product["features"]]
        require(all(f["zone_id"] == r["zone_id"] and f["period_id"] == r["period_id"] for f in attrs), "历史斑块归属错误")
        candidates = [f for f in attrs if f["category"] in {"increase","decrease"}]
        require(len(candidates) == r["candidate_count"], "候选数量与地图不符")
        occurrences += len(candidates)
    with TemporaryDirectory() as temporary, serve_demo(root, Path(temporary)) as port:
        api = DemoAPI(port)
        report = api.get("/api/pro/report/summary", zone_id=SOUTH, period=SUMMER_PERIOD)
        require(report["version"] == VERSION and report["mode"] == "work", "正式报表工作区错误")
        require(len(report["zones"]) == 8, "分区目录不完整")
        require(not RETIRED_REPORT_FIELDS.intersection(report) and
                {"field_observations", "sources", "optical", "patches", "checks"} <= report.keys(),
                "报告应围绕图斑、覆盖、观测与证据组织")
        r = report["optical"]
        require(abs(r["common_ha"] - 50.06) < .011, "南帮两期10米共同范围变化")
        delta = r["methods"]["snap"]["delta"]
        require(abs(delta["mean"] - 7.35) < .02 and abs(delta["p10"] + 7.26) < .02, "南帮像元差值分布未对上原始产品")
        p = report["inspection_period"]
        require(p and abs(p["decrease_candidate_ha"] - 15.91043) < .001, "未取到本时段的20米斑块")
        require(p["before_date"] == report["before"][0] and p["after_date"] == report["after"][0], "报告误用了其他日期的地图")
        preview = api.get("/api/pro/report/preview", zone_id=SOUTH, period=SUMMER_PERIOD)
        require(preview["settings"] == report["settings"] and preview["scope"] == report["scope"]
                and preview["snap"] == r["methods"]["snap"] and preview["change_pp"] == report["thresholds"]["change_pp"],
                "简报预览的范围、盖度或阈值与导出证据不一致")
        areas = ("observed_ha", "increase_candidate_ha", "decrease_candidate_ha")
        patches = [{"category": f["properties"]["category"], "geometry": f["geometry"]} for f in report["patches"]]
        require(preview["spectral"] == {key: p[key] for key in areas} and preview["map_patches"] == patches,
                "简报地图的光谱统计或斑块与导出证据不一致")
        require(not any(row.get("id", "").startswith("demo-") for row in report["field_observations"]),
                "演示观测泄入正式简报")
        study = api.get("/api/pro/remote/phenology")
        for product in study["maps"]:
            require(sha(root/"data/remote23/phenology"/(product["id"]+".tif")) == product["sha256"],
                    "宽类别研究栅格哈希不符")
        transfer = study["transfer"]["2025"][SOUTH]["methods"]["multi"]["paired_three_class"]
        require(sum(map(sum,transfer["matrix"])) == transfer["pairs"], "不同年度验证的分母不符")
        with closing(HTTPConnection("127.0.0.1", port, timeout=90)) as conn:
            conn.request("GET", "/api/pro/report/document?" + urlencode({"zone_id": SOUTH, "period": SUMMER_PERIOD}))
            response = conn.getresponse()
            html = response.read().decode("utf8")
            require(response.status == 200 and all(token in html for token in ("<svg", "南帮", f"{p['decrease_candidate_ha']:.2f}", "现场", "调查记录与数据来源")),
                    "离线HTML缺少实测范围、候选图或分区说明")
        closed = require_evaluation_only(api)
        field = check_field_observation(api)
        review = check_spatial_review(api, p["period_id"])
    return {"version": VERSION, "passed": True, "checks": {"unique_native_passes": len(products), "unique_dates": len(days),
            "verified_study_passes": len(inventory), "period_status": dict(Counter(r["status"] for r in catalog["periods"])),
            "indexed_eligible_zone_periods":len(index),"verified_class_rasters":len(study["maps"]),
            "south_2025_common_30m_class_samples":transfer["pairs"],"south_2025_class_matrix":transfer["matrix"],
            "candidate_occurrences": occurrences, "south_snap_common_ha": r["common_ha"],
            "south_snap_delta_pp": delta, "south_spectral_loss_candidate_ha": p["decrease_candidate_ha"],
            "retired_management_routes_rejected": closed, "field_observation": field, "spatial_review": review}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = verify()
    if args.json:
        write_report(args.json, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
