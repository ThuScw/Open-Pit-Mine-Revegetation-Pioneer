import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np
import rasterio

import phenology23 as p
from remote23 import handle_get


ROOT = Path(__file__).resolve().parents[1]


class PublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = ROOT / p.REL
        cls.app = SimpleNamespace(root=ROOT)
        cls.study = handle_get(cls.app, "phenology", {})

    def test_release_contains_two_years_five_methods_and_quality_bands(self):
        self.assertEqual(self.study["model"]["training_year"], 2021)
        self.assertEqual(self.study["model"]["buffer_m"], 80)
        self.assertEqual(len(self.study["maps"]), 10)
        for years in ("2021", "2025"):
            layers = []
            for item in (row for row in self.study["maps"] if str(row["year"]) == years):
                path = self.root / f"{item['id']}.tif"
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), item["sha256"])
                with rasterio.open(path) as dataset:
                    self.assertEqual(tuple(dataset.res), (20, 20))
                    self.assertEqual(dataset.count, 2)
                    classes, quality = dataset.read()
                    self.assertEqual(set(np.unique(quality)) - {0, 1, 2, 3}, set())
                    self.assertTrue(np.array_equal(classes == 0, quality == 0))
                    self.assertGreater((quality == 1).sum(), 0)
                    layers.append(classes == 0)
                south = item["zones"]["south-w500-e3000"]
                self.assertAlmostEqual(sum(south["class_area_ha"].values()), south["area_ha"], places=3)
            self.assertTrue(all(np.array_equal(layer, layers[0]) for layer in layers))
        raster = handle_get(self.app, "phenology/raster.tif", {"map_id": "2021_multi"})
        self.assertEqual(raster.content_type, "image/tiff")
        self.assertGreater(len(raster.content), 1000)

    def test_landsat_comparison_exposes_transfer_failure_and_denominators(self):
        south = self.study["transfer"]["2025"]["south-w500-e3000"]
        self.assertGreater(south["paired_cells"], 500)
        for model in south["methods"].values():
            self.assertEqual(model["paired_binary"]["pairs"], south["paired_cells"])
            categories = ("missing_cells", "unsupported_training_cells", "abstained_cells", "assigned_cells")
            self.assertEqual(sum(model[key] for key in categories), south["eligible_landsat_cells"])
        seasonal = south["methods"]["multi"]["paired_three_class"]
        self.assertEqual(seasonal["classes"][0]["recall"], 0)
        self.assertIn("背景", south["screening_decision"]["classes_failing_screen"])
        self.assertEqual(self.study["model"]["validation_pixel_m"], 30)

    def test_measured_phase_coverage_constraints_and_real_matched_dates(self):
        phase = self.study["phase"]
        self.assertEqual(phase["catalog_scenes"], 675)
        self.assertLess(phase["reference_cells"]["2"], p.MIN_REFERENCE_CELLS)
        self.assertNotEqual(phase["tracks"]["2021"]["3"]["status"], "可对齐")
        self.assertEqual(phase["tracks"]["2023"]["3"]["status"], "可对齐")
        self.assertEqual(phase["tracks"]["2025"]["3"]["status"], "可对齐")
        matches = [item for item in phase["comparisons"] if item["status"] == "已匹配"]
        self.assertTrue(matches)
        self.assertTrue(any(row["after_date"] != row["calendar_after"] for row in matches))
        for item in matches:
            self.assertLessEqual(item["phase_gap"], p.MAX_PHASE_GAP)
            self.assertGreaterEqual(item["reference_common_share"], p.MIN_PHASE_OVERLAP)
            self.assertLessEqual(item["day_gap"], p.MAX_DAY_GAP)
            for area in item["zones"].values():
                self.assertLessEqual(area["triple_ha"], area["pair_ha"])

    def test_matching_requires_phase_and_branch_before_calendar_distance(self):
        base = {"date": "2021-05-20", "relative_phase": 0.4, "stage": "上升段"}
        comparisons = [
            {"date": "2025-05-20", "relative_phase": 0.41, "stage": "回落段"},
            {"date": "2025-05-21", "relative_phase": 0.51, "stage": "上升段"},
            {"date": "2025-05-25", "relative_phase": 0.42, "stage": "上升段"},
            {"date": "2025-08-01", "relative_phase": 0.4, "stage": "上升段"},
        ]
        self.assertEqual([item[2] for item in p.align_phase(base, comparisons)], ["2025-05-25", "2025-05-21"])


if __name__ == "__main__":
    unittest.main()
