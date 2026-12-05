import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform
from rasterio.enums import Resampling
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from greening_pixels import compare_plot, plot_series, _warp


CRS = 'EPSG:32651'


def rectangle(left, bottom, right, top):
    x, y = transform(CRS, 'EPSG:4326', [left, right, right, left, left], [top, top, bottom, bottom, top])
    return {'type': 'Polygon', 'coordinates': [[list(pair) for pair in zip(x, y)]]}


def write_tiff(path, arrays, descriptions, *, resolution=20, nodata=None, timestamp=None):
    height, width = arrays[0].shape
    with rasterio.open(path, 'w', driver='GTiff', width=width, height=height, count=len(arrays),
                       dtype=arrays[0].dtype, crs=CRS, nodata=nodata,
                       transform=from_origin(500000, 4650000, resolution, resolution)) as output:
        for index, array in enumerate(arrays, 1):
            output.write(array, index)
            output.set_band_description(index, descriptions[index - 1])
        if timestamp:
            output.update_tags(datetime=timestamp, scene_id=path.stem)
            output.scales = tuple(.0001 for _ in arrays)
    return path


class PixelTests(unittest.TestCase):
    def test_reprojection_keeps_zero_qa_and_incomplete_support(self):
        source = SimpleNamespace(crs=CRS, shape=(1, 2), affine=from_origin(500000, 4650000, 20, 20))
        fine = SimpleNamespace(crs=CRS, shape=(2, 4), affine=from_origin(500000, 4650000, 10, 10))
        coarse = SimpleNamespace(crs=CRS, shape=(1, 1), affine=from_origin(500000, 4650000, 40, 20))
        qa = np.array([[1, 0]], dtype=np.uint8)
        np.testing.assert_array_equal(_warp(qa, source, fine, Resampling.nearest),
                                      [[1, 1, 0, 0], [1, 1, 0, 0]])
        self.assertAlmostEqual(_warp(qa.astype(np.float32), source, coarse, Resampling.average)[0, 0], .5)

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.plot = {'id': 'P1', 'version': 2, 'geometry': rectangle(500000, 4649920, 500080, 4650000)}

    def test_indices_and_timestamp_with_documented_calibration(self):
        raw = lambda v: np.full((4, 4), v, dtype=np.uint16)
        path = write_tiff(self.path / 'S2A_new.tif', [raw(v) for v in (2000, 2500, 6000, 4, 1000, 3000, 6000, 3500)],
                          ['red', 'green', 'nir', 'scl', 'B02', 'B05', 'B8A', 'B11'],
                          timestamp='2025-06-02T02:30:00.123456Z')
        calibration = {'ndvi_soil': .1, 'ndvi_vegetation': .9, 'source': 'sample set', 'version': 'c1'}
        result = compare_plot(self.path, self.plot, [path.name], calibration=calibration)
        obs = result['observations'][0]
        stats = obs['metrics']['indices']
        self.assertEqual(result['calibration']['mode'], 'calibrated')
        self.assertEqual(obs['datetime'], '2025-06-02T02:30:00.123456Z')
        self.assertEqual(obs['datetime_local'], '2025-06-02T10:30:00.123456+08:00')
        self.assertAlmostEqual(stats['ndvi']['median'], .5)
        self.assertAlmostEqual(stats['savi']['median'], 1.5 * .4 / 1.3)
        self.assertAlmostEqual(stats['evi2']['p10'], 2.5 * .4 / 2.08)
        self.assertAlmostEqual(stats['ndre']['mean'], 1 / 3)
        self.assertAlmostEqual(stats['bsi']['mean'], (.55 - .70) / 1.25)
        self.assertAlmostEqual(stats['fvc']['mean'], 50.)
        self.assertAlmostEqual(obs['metrics']['green_equivalent_ha'], .32)
        self.assertIsNone(obs['metrics']['target_area_ha'])
        self.assertEqual(result['map']['values'], [[50.] * 4] * 4)
        self.assertEqual(len(result['map']['corners']), 5)
        self.assertEqual(result['map']['layers']['ndvi'][0][0][0], .5)
        self.assertEqual(result['map']['observation_maps'][0]['ndre']['values'][0][0], .3333)
        json.dumps(result, allow_nan=False)
        manual = compare_plot(self.path, {**self.plot, 'target_fvc': .6}, [path],
                              calibration={**calibration, 'transition_fvc': .4})
        self.assertEqual(manual['thresholds']['transition_source'], 'user')
        self.assertEqual(manual['thresholds']['transition_fvc'], .4)
        self.assertEqual(manual['thresholds']['target_fvc'], .6)
        self.assertEqual(manual['observations'][0]['metrics']['target_area_ha'], 0)

    def test_three_dates_common_area_exclusions_and_retention(self):
        plot = {**self.plot, 'target_fvc': .5, 'exclusions': [rectangle(500000, 4649920, 500010, 4650000)]}
        paths = []
        for day, columns in enumerate(([2000, 2000, 9000, 2000], [9000, 2000, 2000, 2000], [9000, 9000, 2000, 2000]), 1):
            red = np.full((4, 4), 2000, dtype=np.uint16)
            nir = np.tile(np.array(columns, dtype=np.uint16), (4, 1))
            qa = np.full_like(red, 4)
            if day == 3:
                nir[0, 0] = 0
            paths.append(write_tiff(self.path / f'S2A_{day}.tif', [red, red.copy(), nir, qa],
                                    ['red', 'green', 'nir', 'scl'], nodata=0,
                                    timestamp=f'2025-06-0{day}T02:30:00Z'))
        result = compare_plot(self.path, plot, paths, calibration={'min_patch_ha': 0})
        metrics = result['metrics']
        self.assertAlmostEqual(metrics['planned_ha'], .56)
        self.assertAlmostEqual(metrics['common_valid_ha'], .54)
        self.assertAlmostEqual(metrics['missing_ha'], .02)
        self.assertAlmostEqual(metrics['gain_ha'], .22)
        self.assertAlmostEqual(metrics['loss_ha'], .16)
        self.assertAlmostEqual(metrics['initial_gain_ha'], .06)
        self.assertAlmostEqual(metrics['retained_ha'], .06)
        self.assertAlmostEqual(metrics['retention_rate_pct'], 100.)
        self.assertAlmostEqual(metrics['persistent_exposure_ha'], .16)
        self.assertAlmostEqual(metrics['redegraded_ha'], .16)
        self.assertEqual(result['map']['categories'][0], ['unknown', 'gain', 'redegraded', 'persistent_exposure'])
        self.assertEqual(result['map']['categories'][1][0], 'retained')
        self.assertIsNone(result['map']['layers']['delta_fvc_pp'][0][0])
        self.assertFalse(result['map']['mask'][0][0])
        self.assertEqual(len(result['patches']['features']), 4)
        with self.assertRaisesRegex(ValueError, '按采集时刻排序'):
            compare_plot(self.path, plot, list(reversed(paths)))
        with self.assertRaisesRegex(ValueError, '同一次过境'):
            compare_plot(self.path, plot, [paths[0], paths[0]])

    def test_imported_bands_keep_ten_and_twenty_meter_support(self):
        bands = {}
        for name, value, pixel in [('B02', 2000, 10), ('B04', 3000, 10), ('B08', 7000, 10),
                                   ('B05', 4000, 20), ('B8A', 7000, 20), ('B11', 4500, 20), ('SCL', 4, 20)]:
            count = 80 // pixel
            file = write_tiff(self.path / f'{name}.tif', [np.full((count, count), value, dtype=np.uint16)],
                              [name], resolution=pixel, nodata=0)
            bands[name] = {'file': file.name, 'scale': .0001, 'offset': -.1, 'native_pixel_m': pixel}
        path = self.path / 'scene.json'
        path.write_text(json.dumps({'id': 'S2A_native', 'scene_id': 'S2A_native--crop', 'datetime': '2025-06-02T02:30:00Z',
                                    'source': 'copernicus-sentinel2', 'bands': bands}), encoding='utf-8')
        result = compare_plot(self.path, self.plot, [path])
        obs = result['observations'][0]
        self.assertEqual(result['map']['width'], 8)
        self.assertEqual(obs['scene_id'], 'S2A_native--crop')
        self.assertEqual(obs['provenance']['item_id'], 'S2A_native')
        self.assertAlmostEqual(obs['metrics']['indices']['ndvi']['median'], .5)
        self.assertEqual(result['map']['observation_maps'][0]['bsi']['width'], 4)
        self.assertEqual(result['map']['observation_maps'][0]['ndre']['resolution_m'], 20)
        self.assertAlmostEqual(obs['metrics']['indices']['ndre']['mean'], 1 / 3)
        self.assertAlmostEqual(result['metrics']['common_valid_ha'], .64)

    def test_hls_bit_quality_and_unavailable_area(self):
        bands = {}
        for name, vals in [('B02', [2000, 2000]), ('B04', [3000, 3000]), ('B05', [7000, 7000]),
                           ('B06', [4500, 4500]), ('Fmask', [0, 2])]:
            file = write_tiff(self.path / f'{name}.tif', [np.tile(np.array(vals, dtype=np.uint16), (2, 1))],
                              [name], resolution=30)
            bands[name] = {'file': file.name, 'scale': .0001, 'offset': 0}
        (self.path / 'scene.json').write_text(json.dumps({'id': 'HLS.L30.example', 'datetime': '2025-06-02T02:30:00Z',
                                                         'source': 'hls', 'bands': bands}), encoding='utf-8')
        result = compare_plot(self.path, self.plot, [self.path])
        self.assertAlmostEqual(result['metrics']['common_valid_ha'], .18)
        self.assertAlmostEqual(result['metrics']['missing_ha'], .46)
        self.assertEqual(result['observations'][0]['quality']['mask_type'], 'FMASK')
        self.assertEqual(result['quality']['status'], 'partial')
        self.assertEqual(result['map']['categories'][0], ['observed', 'unknown', 'unknown'])
        self.assertEqual(result['map']['quality_masks'][0][0], [1, 3, 0])
        reason_areas = result['observations'][0]['quality']['area_by_code_ha']
        self.assertAlmostEqual(reason_areas['3'], .18)
        self.assertAlmostEqual(sum(reason_areas.values()), .64)

    def test_archive_series_preserves_demo_ndvi(self):
        feature = json.loads((ROOT / 'examples/西北坡面演示地块.geojson').read_text(encoding='utf-8'))
        plot = {'id': 'demo', 'version': 1, 'geometry': feature['geometry']}
        crops = (ROOT / 'data/raw/crops').glob('*.tif')
        series = plot_series(ROOT, plot, crops)
        self.assertEqual(len(series), 82)
        self.assertEqual(sum(row['ndvi'] is not None for row in series), 61)
        self.assertEqual([row['datetime'] for row in series], sorted((row['datetime'] for row in series)))
        self.assertTrue(all('T' in row['datetime'] for row in series))

    def test_same_pass_mosaic_fills_missing_area_without_counting_overlap_twice(self):
        paths = []
        for crop, columns in [('west', [8000, 8000, 8000, 0]), ('east', [0, 0, 6000, 6000])]:
            red = np.full((4, 4), 2000, dtype=np.uint16)
            nir = np.tile(np.array(columns, dtype=np.uint16), (4, 1))
            qa = np.full_like(red, 4)
            path = write_tiff(self.path / f'{crop}.tif', [red, red.copy(), nir, qa],
                              ['red', 'green', 'nir', 'scl'], nodata=0, timestamp='2025-06-01T02:30:00Z')
            path.with_suffix('.json').write_text(json.dumps({'item_id': 'S2A_north', 'scene_id': crop,
                                                             'overpass_key': 'S2A:15:20250601'}), encoding='utf-8')
            paths.append(path)
        pixels = []
        rows = plot_series(self.path, self.plot, paths, pixel_sink=lambda row, maps: pixels.append(maps))
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]['metrics']['valid_ha'], .64)
        self.assertEqual(rows[0]['scene_id'], 'west')
        self.assertEqual(pixels[0]['ndvi']['values'][0], [.6, .6, .6, .5])
        sources = rows[0]['provenance']['contributing_scenes']
        self.assertEqual([source['scene_id'] for source in sources], ['west', 'east'])
        self.assertAlmostEqual(sum(source['land_contribution_ha'] for source in sources), .64)


if __name__ == '__main__':
    unittest.main()
