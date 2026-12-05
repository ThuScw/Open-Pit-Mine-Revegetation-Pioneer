import unittest
from green_workbench import time_bins
from green_geometry import validate_exclusions
from green_context import period_summaries, seasonal_deviation


def rectangle(west, south, east, north):
    return {"type": "Polygon", "coordinates": [[[west,south],[east,south],[east,north],
                [west,north],[west,south]]]}


class GreenWorkbenchTests(unittest.TestCase):
    def test_fvc_season_and_reference_use_equal_periods_and_quality(self):
        def obs(day, value, status="accepted", resolution=10):
            return dict(date=day, acquired_at=day+"T02:00:00Z", scene_id=day, fvc=value,
                        ndvi=.4, quality={"status":status}, provenance={"source":"s2"},
                        source_resolution_m=resolution)
        rows = [obs("2018-08-20",.3),obs("2019-08-16",.5),obs("2019-08-22",.7),
                obs("2025-08-17",.99,"partial"),obs("2025-08-18",.9,resolution=20),
                obs("2026-08-21",.6)]
        result = seasonal_deviation(rows)
        self.assertEqual(result["years"], [2018,2019])
        self.assertAlmostEqual(result["delta_fvc_pp"], 15)
        may = [obs("2026-05-01",.2),obs("2026-05-02",.4)]
        season = period_summaries(rows + may)["growing_seasons"][-1]
        self.assertEqual(season["fvc_months_present"], [5,8])
        self.assertAlmostEqual(season["mean_fvc"], .45)
        self.assertTrue(season["partial"])

    def test_beijing_time_buckets_retain_scenes_and_empty_slots(self):
        rows = [{"scene_id": key, "acquired_at": stamp, "ndvi": ndvi} for key, stamp, ndvi in [
            ("a", "2025-05-31T17:00:00Z", .4), ("b", "2025-05-31T18:00:00Z", None),
            ("c", "2025-06-01T04:00:00Z", .6), ("d", "2025-06-02T10:00:00Z", .7)]]
        bins = time_bins(rows, 6, "2025-06-01")
        self.assertEqual([b["count"] for b in bins], [2,0,1,0])
        self.assertEqual(bins[0]["valid_count"], 1)
        self.assertEqual(bins[0]["observations"], ["a","b"])
        with self.assertRaises(ValueError):
            time_bins(rows, 0)

    def test_exclusions_can_share_edges_but_not_area(self):
        plot = rectangle(0,0,10,10)
        validate_exclusions(plot,[rectangle(0,0,3,4), rectangle(3,0,6,4)])
        with self.assertRaisesRegex(ValueError,"重叠"):
            validate_exclusions(plot,[rectangle(0,0,3,4), rectangle(2,0,6,4)])
        with self.assertRaisesRegex(ValueError,"边界内"):
            validate_exclusions(plot,[rectangle(9,9,11,11)])
