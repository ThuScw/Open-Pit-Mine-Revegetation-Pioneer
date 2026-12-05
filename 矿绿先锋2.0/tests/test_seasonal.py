import unittest
from seasonal import make_outlook


def summers():
    return [{"date": f"{year}-{month}-15", "ndvi": 0.4 + (year - 2020) * 0.05}
            for year in range(2020, 2027) for month in ("06", "08")]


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
