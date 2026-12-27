import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

import local_monitoring
from assessment_report import build_dossier, document
from server import App
from tools.local_samples import compare, candidate_dates, SHIFTS

ROOT = Path(__file__).resolve().parents[1]


class LocalSampleTests(unittest.TestCase):
    def test_no_repeated_day_or_sparse_or_unpaired_estimate(self):
        def image(value):
            return np.full((2, len(SHIFTS), 40), value, dtype=float)
        series = {"2025-10-04":image(30), "2026-10-04":image(50), "2026-10-06":image(65)}
        def run():
            return compare(series, candidate_dates(series, 2025, 2026, (10,)))
        self.assertEqual(run(), {"n":0, "usable":False})
        series["2025-10-15"] = image(60)
        series["2026-10-19"] = image(90)
        self.assertFalse(run()["usable"])
        series["2026-10-15"] = image(60)
        series["2025-10-04"][:, :, :13] = np.nan
        self.assertEqual(run(), {"n":27, "usable":False})
        series["2025-10-04"][:, :, 12] = 30
        result = run()
        self.assertEqual(result["n"], 28)
        self.assertEqual(result["delta_pp"], 10)
        self.assertEqual(result["positions"], 29)
        self.assertEqual(len(result["pairs"]), 2)
        for day in series:
            series[day] = series[day][:,:,15:39]
        self.assertEqual(run(), {"n":24, "usable":False})

    def test_scene_inventory_and_pixel_support(self):
        data = local_monitoring.catalogue(ROOT)
        ledger = json.loads((ROOT/"data/coverage/passes.json").read_text(encoding="utf8"))
        actual = [a["id"] for a in data["assets"]]
        self.assertEqual(actual,[r["id"] for r in ledger if r["source"] == "s2" and r["status"] != "missing"])
        self.assertEqual(set(data["zones"]), {"north-w200-e2000","road-w1200-e100","repair-works"})
        for zone in data["zones"].values():
            self.assertEqual(len(zone["observations"]), len(actual))
            self.assertEqual(sum(r["daily"] for r in zone["observations"]),len({r["date"] for r in zone["observations"]}))
            for obs in zone["observations"]:
                self.assertTrue(0 <= obs["n"] <= len(zone["points"]))
                self.assertEqual(obs["snap"] is None, obs["n"] == 0)
            for row in zone["periods"]:
                if not row["usable"]:
                    self.assertNotIn("delta_pp",row)
                    continue
                self.assertEqual(len(set(row["samples"])),row["n"])
                self.assertGreaterEqual(row["n"], max(25,len(zone["points"])*.7))
                self.assertAlmostEqual(row["after_pct"]-row["before_pct"],row["delta_pp"],places=3)
                self.assertAlmostEqual(np.mean(row["pixel_delta_pp"]),row["delta_pp"],places=3)
                self.assertLessEqual(row["shift_min_pp"],row["delta_pp"])
                self.assertGreaterEqual(row["shift_max_pp"],row["delta_pp"])

    def test_local_reports_use_only_their_own_dates_and_locations(self):
        data = local_monitoring.catalogue(ROOT)
        with tempfile.TemporaryDirectory() as temp:
            app = App(state=Path(temp)/"state")
            for zone_id,zone in data["zones"].items():
                report = build_dossier(app,{"zone_id":zone_id})
                row = report["local"]["comparison"]
                self.assertEqual(row["id"],"local-october-2025-2026")
                self.assertFalse(report["scope"]["eligible"])
                self.assertIsNone(report["optical"])
                self.assertIsNone(report["scope"]["core_geometry"])
                self.assertFalse(report["patches"])
                self.assertEqual({r["acquired_utc"][:10] for r in report["scene_evidence"]},
                                 set(report["before"]+report["after"]))
                self.assertTrue(all(day[5:7]=="10" for day in report["before"]+report["after"]))
                self.assertEqual(report["local"]["points"], [zone["points"][i] for i in row["samples"]])
                html = document(report)
                self.assertIn("配对像元中心",html)
                self.assertIn(zone["label"],html)
                self.assertNotIn("仅定位",html)
                self.assertNotIn("本期复绿变化",html)
            with self.assertRaises(ValueError):
                build_dossier(app,{"zone_id":"road-w1200-e100","period":"local-summer-2025-2026"})
            self.assertNotIn("local",build_dossier(app,{"zone_id":"south-w500-e3000"}))
