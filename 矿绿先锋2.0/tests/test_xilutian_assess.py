"""Numerical regressions for West Pit quality, comparison and offline map support."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np
from rasterio.crs import CRS
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from greening_pixels import Grid
from xilutian_assess import (
    change_signal, comparable_pairs, spatial_holdouts, spectral_decisions, vegetation_indices, write_map,
)


def fake_scene(year, month, day):
    return SimpleNamespace(time=datetime(year, month, day, 2, 48, tzinfo=timezone.utc))


def test_grid(shape, resolution=20):
    return Grid(CRS.from_epsg(32651), from_origin(570000, 4634000, resolution, resolution),
                shape, np.full(shape, resolution ** 2 / 10000), np.ones(shape, dtype=bool))


class WestPitAssessmentTests(unittest.TestCase):
    def test_nirv_and_msavi2_attenuate_dark_high_ndvi(self):
        indices = vegetation_indices(np.array([.02, .12, .02]), np.array([.08, .48, .08]),
                                     np.array([True, True, False]))
        np.testing.assert_allclose(indices["ndvi"][:2], [.6, .6])
        np.testing.assert_allclose(indices["nirv"][:2], [.048, .288])
        self.assertLess(indices["msavi2"][0], indices["msavi2"][1])
        self.assertAlmostEqual(indices["baseline"][0], 100 * (.6 - .1) / (.8 - .1))
        self.assertTrue(np.isnan(indices["msavi2"][2]))

    def test_cross_year_pairs_need_common_clear_area_and_close_calendar_dates(self):
        area = np.full((2, 10), .04)
        early = np.ones((2, 10), dtype=np.uint8)
        early[0, :3] = 0
        late = np.ones((2, 10), dtype=np.uint8)
        late[1, :3] = 0
        clear = np.ones((2, 10), dtype=np.uint8)
        records = [(fake_scene(2021, 7, 17), {20: {"qa": early}}),
                   (fake_scene(2022, 7, 15), {20: {"qa": late}}),
                   (fake_scene(2024, 8, 25), {20: {"qa": clear}})]
        self.assertEqual(list(comparable_pairs(records, area)), [])
        records.append((fake_scene(2025, 7, 11), {20: {"qa": clear}}))
        [(phase, gap, before, after)] = comparable_pairs(records, area, fixed_years=(2021, 2025))
        self.assertEqual((phase, gap, before[0].time.year, after[0].time.year), ("summer", 6, 2021, 2025))

    def test_holdout_training_support_has_spatial_buffer(self):
        grid = test_grid((48, 58))
        scope = np.ones(grid.shape, dtype=bool)
        repetitions = np.zeros(scope.size, dtype=int)
        for key, train, held in spatial_holdouts(grid, scope):
            x_id, y_id = map(int, key.split("_"))
            repetitions += held
            row, col = np.indices(grid.shape)
            x, y = grid.affine @ (col[scope] + .5, row[scope] + .5)
            horizontal = np.maximum(np.maximum(400 * x_id - x[train], x[train] - 400 * (x_id + 1)), 0)
            vertical = np.maximum(np.maximum(400 * y_id - y[train], y[train] - 400 * (y_id + 1)), 0)
            self.assertTrue(np.all(np.hypot(horizontal, vertical) >= 80))
            self.assertFalse((train & held).any())
        np.testing.assert_array_equal(repetitions, 1)

    def test_spectral_map_retains_dark_and_ambiguous_pixels_as_unresolved(self):
        scores = np.array([[.10, .81, .09], [.45, .50, .05], [.10, .81, .09], [.09, .25, .66]])
        np.testing.assert_array_equal(spectral_decisions(scores, np.array([.35, .25, .14, .22])), [2, 4, 4, 3])

    def test_change_requires_contiguous_area_and_no_opposing_red_edge(self):
        grid = test_grid((2, 6))
        before = {"qa": np.ones(grid.shape), "msavi2": np.full(grid.shape, .25),
                  "nirv": np.full(grid.shape, .12), "ndre": np.full(grid.shape, .33)}
        after = {key: value.copy() for key, value in before.items()}
        after["msavi2"][0, :4] += .06
        after["nirv"][0, :4] += .03
        after["ndre"][0, 3] -= .03
        after["msavi2"][1, 5] += .06
        after["nirv"][1, 5] += .03
        codes = change_signal({20: before}, {20: after}, grid.area_ha)
        np.testing.assert_array_equal(codes[0], [2, 2, 2, 1, 1, 1])
        self.assertEqual(codes[1, 5], 1)

    def test_map_contains_four_georeferenced_corners_and_null_mask(self):
        grid = test_grid((2, 3))
        grid.area_ha[0, 0] = 0.
        values = np.array([[.24, .32, .26], [np.nan, .28, .31]])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            entry = write_map(root, "ndre", grid, grid.area_ha, values, {"date": "2025-07-11"})
            layer = json.loads((root / entry["url"]).read_text(encoding="utf-8"))
        self.assertEqual((layer["width"], layer["height"], layer["resolution_m"]), (3, 2, 20))
        self.assertEqual(layer["values"], [[None, .32, .26], [None, .28, .31]])
        self.assertEqual(len(layer["corners"]), 5)
        self.assertEqual(layer["corners"][0], layer["corners"][-1])
        self.assertGreater(layer["corners"][0][1], layer["corners"][3][1])


if __name__ == "__main__":
    unittest.main()
