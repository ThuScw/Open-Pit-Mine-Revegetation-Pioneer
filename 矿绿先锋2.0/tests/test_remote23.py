import csv
import io
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import remote23 as remote
from server import App


ROOT = Path(__file__).resolve().parents[1]


class RemoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = remote.Archive(ROOT)
        cls.south = next(feature for feature in cls.data.features
                         if feature["properties"]["id"] == "south-w500-e3000")
        cls.area = remote.required_scope(cls.data, cls.south)

    def test_original_rasters_reproduce_south_and_compare_on_fixed_footprint(self):
        default = remote.summarise_pair(self.data, self.area, remote.DEFAULT_PAIR)
        snap = default["methods"]["snap"]
        self.assertAlmostEqual(snap["common_ha"], 50.06, places=2)
        self.assertAlmostEqual(snap["delta"]["mean"], 7.35, places=2)
        self.assertAlmostEqual(snap["gain_ha"], 12.77, places=2)
        self.assertAlmostEqual(snap["loss_ha"], 2.32, places=2)
        self.assertAlmostEqual(snap["gain_ha"] + snap["loss_ha"] + snap["stable_ha"], snap["common_ha"])
        self.assertAlmostEqual(snap["after_cover_ha"] - snap["before_cover_ha"], snap["net_cover_ha"], places=3)
        self.assertAlmostEqual(default["method_difference"]["snap_vs_ndvi"]["mae_pp"], 4.57, places=1)
        self.assertGreater(default["method_difference"]["terrain_vs_ndvi"]["common_ha"], 0)
        main = remote.summarise_pair(self.data, self.area, "summer_fixed_main")
        alt = remote.summarise_pair(self.data, self.area, "summer_fixed_alt")
        self.assertEqual(main["common_ha"], alt["common_ha"])
        self.assertAlmostEqual(main["common_ha"], 44.52, places=2)
        self.assertGreater(alt["methods"]["snap"]["delta"]["mean"] - main["methods"]["snap"]["delta"]["mean"], 10)

    def test_native_cross_sensor_comparison_is_labeled_and_counts_coarse_cells(self):
        geometry = self.south["properties"]["analysis_geometry"]
        output = remote.landsat_comparison(self.data, geometry)
        self.assertEqual([2021, 2025], [item["year"] for item in output])
        for year in output:
            self.assertGreater(year["comparable_pixels"], 50)
            self.assertEqual(sum(map(sum, year["matrix"])), year["comparable_pixels"])
            self.assertLess(year["comparable_pixels"], year["scope_pixels"])
        self.assertEqual(remote.reference_info(self.data)["independent_pairs"], 0)

    def test_unknown_and_held_areas_have_explicit_denominators(self):
        persistence = remote.persistence(self.data, self.area)
        for name in ("gain", "loss"):
            row = persistence[name]
            self.assertAlmostEqual(row["summer_candidate_ha"], row["three_season_observed_ha"] + row["three_season_unknown_ha"])
            self.assertLessEqual(row["all_three_retained_ha"], row["three_season_observed_ha"])
        map_data = remote.map_grid(self.data, self.south, remote.DEFAULT_PAIR)
        self.assertGreater(map_data["width"], 0)
        self.assertEqual(set(map_data["layers"]), {"before", "after", "change"})

    def test_stratified_plan_persists_validation_and_tracks_unknown(self):
        plan = remote.field_plan(self.data, self.south, per_stratum=4, seed=199)
        self.assertEqual(plan, remote.field_plan(self.data, self.south, per_stratum=4, seed=199))
        self.assertEqual(len(plan["rows"]), 12)
        for row in plan["rows"]:
            expected = {"增加": 60, "损失": 30, "稳定": 50}[row["stratum"]]
            row.update(before_pct=50, after_pct=expected - 1 if row["stratum"] == "损失" else expected,
                       reference_kind="field", reference_source="合成测试输入")
        csv_buffer = io.StringIO()
        writer = csv.DictWriter(csv_buffer, fieldnames=plan["rows"][0].keys())
        writer.writeheader()
        writer.writerows(plan["rows"])
        with TemporaryDirectory() as tmp:
            app = App(ROOT, state=tmp)
            saved = remote.handle_post(app, "validate", {
                "zone_id": "south-w500-e3000", "per_stratum": 4, "seed": 199,
                "use_sampling_plan": True, "samples_csv": csv_buffer.getvalue()})
            self.assertTrue(saved["saved"])
            self.assertEqual(saved["matched_samples"], 12)
            self.assertTrue(saved["change_area_estimate"])
            self.assertAlmostEqual(sum(row["adjusted_ha"] for row in saved["change_area_estimate"]["area"]),
                                   plan["population_ha"])
            reopened = remote.handle_get(App(ROOT, state=tmp), "validation", {"zone_id": "south-w500-e3000"})
            self.assertEqual(saved["id"], reopened["runs"][0]["id"])
            self.assertEqual(reopened["runs"][0]["matched_dates"], list(remote.SUMMER))
            summary = remote.with_history(app, {"zones": [{
                "id": "south-w500-e3000", "zone_id": "south-w500-e3000", "scope_type": "设计参考核心",
                "geometry": self.south["properties"]["analysis_geometry"]}], "reference": {}})
            self.assertEqual(summary["zones"][0]["validation"]["matched_samples"], 12)

    def test_real_geometry_upload_calculates_scope_and_rejects_overlaps(self):
        feature = self.south
        geom = feature["properties"]["analysis_geometry"]
        uploaded = remote.upload_feature({"geojson": {"type": "Feature", "geometry": geom}})
        selected, size = self.data.mask(uploaded[0]["properties"]["analysis_geometry"])
        self.assertTrue(np.array_equal(selected, self.area))
        self.assertTrue(math.isclose(size, self.data.area(selected), abs_tol=2))
        invalid = {"type": "MultiPolygon", "coordinates": remote.geometry_parts(geom) * 2}
        with self.assertRaisesRegex(ValueError, "拓扑"):
            remote.validate_geometry(invalid)

    def test_registered_monitoring_boundary_sets_the_remote_analysis_scope(self):
        with TemporaryDirectory() as tmp:
            app = App(ROOT, state=Path(tmp) / "state_demo")
            scope = remote.feature_for(app, self.data, {"unit_id": "demo-a", "zone_id": "west-28-5"})
            self.assertEqual(scope["properties"]["zone_id"], "west-28-5")
            self.assertEqual(scope["properties"]["scope_type"], "监测边界")
            historical_scope = {"properties": {**scope["properties"], "scope_type": "工程作业小班"}}
            self.assertEqual(remote.scope_key(historical_scope), remote.scope_key(scope))
            selected = remote.required_scope(self.data, scope)
            self.assertGreater(self.data.area(selected), 0)
            self.assertLess(self.data.area(selected), 10)
            comparison = remote.summarise_pair(self.data, selected, "custom:2021-05-18:2025-07-11")
            self.assertEqual(comparison["before_dates"], ["2021-05-18"])
            self.assertLessEqual(comparison["common_ha"], self.data.area(selected))
            with self.assertRaisesRegex(ValueError, "对应"):
                remote.feature_for(app, self.data, {"unit_id": "demo-a", "zone_id": "east-end"})

    def test_intervals_and_invalid_reference(self):
        values = [(float(index - 4), (index, 0)) for index in range(10)]
        summary = remote.regression_metrics(values)
        self.assertLess(summary["interval95_pp"]["bias"][0], summary["bias_pp"])
        self.assertGreater(summary["interval95_pp"]["bias"][1], summary["bias_pp"])
        self.assertIsNone(remote.regression_metrics(values[:4])["interval95_pp"])
        self.assertIn(remote.match_reference_day(self.data, "2025-01-01"),self.data.scenes)
        with self.assertRaises(ValueError):
            remote.match_reference_day(self.data, "2017-12-01")
        with self.assertRaises(ValueError):
            from types import SimpleNamespace
            remote.match_reference_day(SimpleNamespace(scenes=["2024-12-31","2025-01-02"]), "2025-01-01")


if __name__ == "__main__":
    unittest.main()
