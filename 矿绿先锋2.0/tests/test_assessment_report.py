import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assessment_report import build_dossier, choices, document, region_context, route_professional
from server import App


class RevegetationReportTests(unittest.TestCase):
    def test_locator_highlights_only_the_requested_design_unit(self):
        root = Path(__file__).resolve().parents[1]
        zones = json.loads((root / "data/xilutian21/design_zones.geojson").read_text(encoding="utf8"))
        for feature in zones["features"]:
            zone = feature["properties"]
            report = {"settings": {"zone_id": zone["id"]}, "scope": {"zone": zone["name"]}}
            with self.subTest(zone=zone["id"]):
                label, locator = region_context(report, True)
                self.assertIn(zone["name"], label)
                self.assertIn("5 个主区 · 8 个地块", locator)
                self.assertEqual(locator.count("<li"), 8)
                self.assertEqual(locator.count("class='current'"), 1)
                self.assertIn(zone["name"], locator.split("class='current'>")[1].split("</li>")[0])
                self.assertEqual(locator.count(">G"), 6)
                self.assertNotIn("<script", locator)
                self.assertEqual(region_context(report, False), (label, ""))

    def test_seasonal_composite_has_no_single_pair_map(self):
        rows = [{"id":"composite", "before_dates":["2021-07-17","2021-07-27"], "after_dates":["2025-07-11"]}]
        spot = {"period_id":"single","before_date":"2021-07-17","after_date":"2025-07-11"}
        match = choices(rows, [spot])
        self.assertIsNone(match["opt-composite"][3])
        self.assertEqual(match["obs-single"][3], spot)

    def test_approved_unit_does_not_inherit_zone_map_or_another_date_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            app = App(state=Path(temp)/"state_demo")
            base = route_professional(app,"GET","/api/pro/field/summary",{"zone_id":"west-28-5"})
            unit = {**base["units"][0], "id":"approved-unit", "geometry_stage":"approved"}
            dates = ["2021-07-17","2025-07-11"]
            def fixture(a,method,path,params):
                if path.endswith("/field/summary"):
                    return {**base,"units":[unit]}
                if path.endswith("/remote/summary"):
                    return {"scenes":[{"date":d} for d in dates],"thresholds":{},
                            "zones":[{"id":unit["id"],"scope_ha":1, "validation":{"comparison_dates":["other"]},
                                      "comparisons":[{"id":"test", "before_dates":dates[:1], "after_dates":dates[1:]}]}]}
                if path.endswith("/remote/validation"):
                    return {"runs":[{"comparison_dates":["other"]}]}
                if path.endswith("/inspection/pairs"):
                    return {"pairs":[{"period_id":"zoneperiod", "before_date":dates[0], "after_date":dates[1]}]}
                if path.endswith("/inspection/summary"):
                    return {"periods":[],"reviews":[],"statistics":[]}
                raise AssertionError(path)
            with patch("assessment_report.route_professional", side_effect=fixture):
                report = build_dossier(app, {"unit_id":unit["id"]})
            self.assertEqual(report["field_observations"], [])
            self.assertEqual(report["mine_vegetation"], base["mine_vegetation"])
            self.assertIsNone(report["inspection_period"])
            self.assertIsNone(report["validation"])
            self.assertEqual(report["scope"]["boundary_stage"], "approved")
            self.assertTrue(all(not p["patches"] for p in report["periods"]))

    def test_demo_sources_and_samples_are_rendered_with_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            app = App(state=Path(temp)/"state_demo")
            def fixture(a,method,path,params):
                if path.endswith("/remote/summary"):
                    return {"scenes":[], "zones":[], "thresholds":{"change_pp":10}}
                if path.endswith("/inspection/summary"):
                    return {"periods":[], "reviews":[], "statistics":[]}
                if path.endswith("/inspection/pairs"):
                    return {"pairs":[{"period_id":"test","before_date":"2022-06-15","after_date":"2024-06-15"}]}
                if path.endswith("/inspection/patches"):
                    return {"features":[], "period":{"period_id":"test","observed_ha":0,"unsupported_ha":1,
                            "increase_candidate_ha":0,"decrease_candidate_ha":0}}
                if path.endswith("/field/summary"):
                    result=route_professional(a,method,path,params)
                    sample={"plot_id":"S-1","source_id":"field-notebook","zone_id":"west-28-5","layer":"tree","species":"刺槐",
                            "effective_area_m2":100,"sampled_count":10,"alive_count":8,"dead_count":1,"unknown_count":1}
                    result["observations"]=[{**sample,"date":d} for d in ("2021-07-01","2023-07-01","2025-07-01")]
                    result["sources"].append({"id":"field-notebook","title":"样方手簿"})
                    return result
                raise AssertionError(path)
            with patch("assessment_report.route_professional",side_effect=fixture):
                report=build_dossier(app,{})
            html=document(report)
            self.assertEqual(report["mode"], "demo")
            self.assertEqual([r['date'] for r in report["field_observations"]],['2023-07-01'])
            self.assertIn("演示工作区", html)
            self.assertIn("样方手簿", html)
            for content in (html, document(report, embed_photos=False)):
                self.assertIn("矿区主要树种", content)
                self.assertIn("刺槐、柳树、山楂树、尖把梨、沙棘树、紫穗槐", content)
                self.assertNotIn("项目组提供", content)
                self.assertNotIn("抚顺西露天矿全矿", content)
                self.assertIn("乔木 / 刺槐", content)
                self.assertNotIn("乔木 / 尖把梨", content)
                self.assertNotIn("灌木 / 紫穗槐", content)
            self.assertTrue(set(report).isdisjoint({"ledger","phases","policy_evaluations","restoration_rates","targets","tasks"}))
            for name in ("签认","现行应做","工程完成率","派发","待处置"):
                self.assertNotIn(name,html)
