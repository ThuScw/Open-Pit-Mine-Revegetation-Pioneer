import base64
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
import warnings

import numpy as np
import rasterio
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform_geom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from green_imagery import MAX_DIMENSION, _display_grid, quicklook


CRS = 'EPSG:32651'
EXTENT = (500000, 4650000)
INSTANT = '2025-07-11T02:34:00Z'


def geometry(radius):
    left, top = EXTENT
    points = [[left, top], [left + radius, top], [left + radius, top - radius],
              [left, top - radius], [left, top]]
    return transform_geom(CRS, 'EPSG:4326', {'type': 'Polygon', 'coordinates': [points]})


def fixture_tiff(path, bands, labels):
    with rasterio.open(path, 'w', driver='GTiff', width=8, height=8, count=len(bands),
                       dtype='uint16', nodata=65535, crs=CRS, transform=from_origin(*EXTENT, 10, 10)) as output:
        output.write(np.asarray(bands, dtype=np.uint16))
        output.update_tags(datetime=INSTANT)
        for i, label in enumerate(labels, 1):
            output.set_band_description(i, label)
        output.scales = tuple(.0001 if label not in ('scl', 'Fmask') else 1 for label in labels)


def png_array(preview):
    raw = base64.b64decode(preview['data_url'].split(',')[1], validate=True)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', NotGeoreferencedWarning)
        with MemoryFile(raw) as mem, mem.open() as dataset:
            return dataset.read()


class ImageryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.plot = {'geometry': geometry(80)}

    def manifest(self, values, name):
        bands = {}
        for key, data in values.items():
            path = self.root / f'{key}.tif'
            fixture_tiff(path, [data], [key])
            bands[key] = {'file': path.name, 'scale': .0001}
        path = self.root / 'scene.json'
        path.write_text(json.dumps({'scene_id': name, 'source': name, 'datetime': INSTANT, 'bands': bands}))
        return path

    def test_legacy_composite_uses_nir_red_green_and_masks_cloud(self):
        qa = np.full((8, 8), 4)
        qa[:, :4] = 9
        path = self.root / 'S2B_archive.tif'
        fixture_tiff(path, [np.full_like(qa, n) for n in (1300, 2200, 3600)] + [qa],
                     ['red', 'green', 'nir', 'scl'])

        preview = quicklook(self.root, path, self.plot)
        self.assertEqual(preview['bands'], ['nir', 'red', 'green'])
        self.assertIn('假彩色', preview['label'])
        png = png_array(preview)
        clear = png[3] == 255
        self.assertTrue(clear.any())
        self.assertTrue((png[3] == 0).any())
        self.assertTrue((png[0, clear] > png[2, clear]).all())
        self.assertTrue((png[2, clear] > png[1, clear]).all())
        self.assertEqual(preview['crs'], 'EPSG:4326')

    def test_hls_true_color_uses_blue_and_masks_high_aerosol(self):
        qa = np.zeros((8, 8), dtype=np.uint16)
        qa[:, :4] = 192
        values = {name: np.full_like(qa, value) for name, value in
                  {'B02': 700, 'B03': 1000, 'B04': 2000, 'B05': 3500}.items()}
        path = self.manifest({**values, 'Fmask': qa}, 'HLS.L30')
        preview = quicklook(self.root, path, self.plot)
        self.assertEqual(preview['bands'], ['red', 'green', 'blue'])
        self.assertIn('自然色', preview['label'])
        self.assertIn('高气溶胶', preview['quality_mask'])
        png = png_array(preview)
        clear = png[3] == 255
        self.assertTrue(clear.any())
        self.assertTrue((png[3] == 0).any())
        self.assertTrue((png[0, clear] > png[1, clear]).all())
        self.assertTrue((png[1, clear] > png[2, clear]).all())

    def test_no_rgb_when_cloud_obscures_every_pixel(self):
        path = self.root / 'S2B_cloudy.tif'
        grid = np.zeros((8, 8), dtype=np.uint16)
        fixture_tiff(path, [grid + n for n in (1000, 1500, 2000, 9)], ['red', 'green', 'nir', 'scl'])
        preview = quicklook(self.root, path, self.plot)
        self.assertEqual(preview['status'], 'no_valid_pixels')
        self.assertEqual(preview['valid_fraction'], 0)
        self.assertIsNone(preview['data_url'])

    def test_display_grid_caps_large_preview(self):
        _, width, height, _ = _display_grid(geometry(60_000), 10)
        self.assertLessEqual(height, MAX_DIMENSION)
        self.assertLessEqual(width, MAX_DIMENSION)
        self.assertGreaterEqual(min(width, height), MAX_DIMENSION - 4)


if __name__ == '__main__':
    unittest.main()

