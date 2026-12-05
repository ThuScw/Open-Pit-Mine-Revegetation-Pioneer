import unittest
from seasonal import make_outlook


def summers():
    return [{"date": f"{year}-{month}-15", "ndvi": 0.4 + (year - 2020) * 0.05}
            for year in range(2020, 2027) for month in ("06", "08")]


def greenup_season(year, before, after):
    points = [("03-20", .14), (before, .16), (after, .41), ("06-12", .56),
              ("07-10", .71), ("08-16", .61), ("09-20", .32), ("11-05", .05)]
    return [{"date": f"{year}-{day}", "ndvi": value} for day, value in points]


def greenup_history():
    return (greenup_season(2021, "04-10", "04-20") + greenup_season(2022, "04-12", "04-22") +
            greenup_season(2023, "04-11", "04-25"))


class SeasonalTests(unittest.TestCase):
    def test_future_and_preproject_observations_are_excluded(self):
        response = make_outlook(summers(), "2024-07-01", {"start_date": "2021-01-01"})
        self.assertNotIn(2020, [s["year"] for s in response["phenology"]])
        for row in response["forecast"]:
            self.assertLessEqual(max(row["training_years"]), 2023)
            self.assertEqual(row["target_year"], 2024)
        for group in response["backtests"]:
            for row in group["runs"]:
                self.assertLess(max(row["training_years"]), row["target_year"])
        self.assertFalse(response["phenology"][-1]["target_supported"])

    def test_empty_and_pending_origins(self):
        self.assertIsNone(make_outlook([], "2025-07-01")["forecast"][0]["estimate"])
        half, year = make_outlook(summers(), "2025-10-01")["forecast"]
        self.assertEqual(half["status"], "pending_origin")
        self.assertIsNone(half["estimate"])
        self.assertEqual(year["origin"], "2025-08-31")
        self.assertEqual(year["target_year"], 2026)

    def test_same_day_is_one_observation_for_season_only(self):
        rows = summers()
        result = make_outlook(rows + rows, "2025-12-31")
        self.assertTrue(all(s["observed_days"] == 2 for s in result["phenology"]))
        self.assertTrue(all(s["sos"] is None for s in result["phenology"]))
        self.assertEqual(result["backtests"][0]["n"], 4)

    def test_autumn_predictor_is_available_only_to_later_origin(self):
        rows = summers() + [{"date": f"{year}-10-15", "ndvi": .3 + (year-2020)*.06}
                            for year in range(2020, 2027)]
        result = make_outlook(rows, "2026-05-01")
        half, full_year = result["forecast"]
        self.assertEqual(half["signal_pairs"], 5)
        self.assertIn("岭回归", half["model"])
        revised = rows + [{"date": "2025-10-20", "ndvi": .15}]
        updated = make_outlook(revised, "2026-05-01")["forecast"]
        self.assertNotEqual(half["estimate"], updated[0]["estimate"])
        self.assertEqual(full_year, updated[1])

    def test_greenup_delay_requires_entire_window_after_every_reference_year(self):
        rows = greenup_history() + greenup_season(2024, "05-11", "05-21")
        result = make_outlook(rows, "2024-09-01")
        match = result["greenup_comparison"]
        self.assertEqual(match["status"], "delayed")
        self.assertEqual(match["current_sos"], ["2024-05-11", "2024-05-21"])
        self.assertEqual(match["reference_years"], [2021, 2022, 2023])
        self.assertEqual(match["reference_sos_md"], ["04-10", "04-25"])
        self.assertEqual(match["delay_days"], [16, 41])
        self.assertEqual(match["review_window"], ["2025-04-10", "2025-05-21"])
        self.assertTrue(any("2025-04-10 至 2025-05-21" in note for note in result["recommendations"]))

    def test_touching_greenup_intervals_do_not_trigger_delay(self):
        rows = greenup_history() + greenup_season(2024, "04-25", "05-07")
        result = make_outlook(rows, "2024-09-01")
        match = result["greenup_comparison"]
        self.assertEqual(match["status"], "overlap")
        self.assertEqual(match["delay_days"][0], 0)
        self.assertIsNone(match["review_window"])

    def test_sparse_current_data_and_sparse_history_remain_insufficient(self):
        current = greenup_season(2024, "05-11", "05-21")
        result = make_outlook(greenup_history() + current, "2024-06-30")["greenup_comparison"]
        self.assertEqual(result["status"], "insufficient_current")
        self.assertIsNone(result["current_sos"])
        self.assertIsNone(result["delay_days"])
        self.assertIn("至少两个月", result["reason"])

        rows = [row for row in greenup_history() if not row["date"].startswith("2022")]
        incomplete_year = [{"date": "2022-06-15", "ndvi": .42}, {"date": "2022-08-15", "ndvi": .45}]
        result = make_outlook(rows + incomplete_year + current, "2024-09-01")["greenup_comparison"]
        self.assertEqual(result["status"], "insufficient_history")
        self.assertEqual(result["reference_years"], [2021, 2023])
        self.assertIsNone(result["delay_days"])
        self.assertIn("至少需要 3 个年度", result["reason"])

    def test_current_year_without_observations_does_not_use_last_year_as_current(self):
        result = make_outlook(greenup_history(), "2024-09-01")["greenup_comparison"]
        self.assertEqual(result["year"], 2024)
        self.assertEqual(result["status"], "insufficient_current")
        self.assertEqual(result["reference_years"], [2021, 2022, 2023])
        self.assertIsNone(result["current_sos"])
