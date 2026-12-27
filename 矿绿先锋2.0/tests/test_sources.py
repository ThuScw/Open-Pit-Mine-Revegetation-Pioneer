import hashlib
import json
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path
import sys
import unittest

import rasterio


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from satellite_sources import import_scene, list_imported


class ImportedSourceTests(unittest.TestCase):
    def test_demo_sources_open_offline_on_native_grids(self):
        expected = {
            's2': {'B02': 10, 'B03': 10, 'B04': 10, 'B05': 20, 'B08': 10,
                   'B8A': 20, 'B11': 20, 'SCL': 20},
            'hls-l30': dict.fromkeys(('B02', 'B03', 'B04', 'B05', 'B06', 'Fmask'), 30),
            'hls-s30': dict.fromkeys(('B02', 'B03', 'B04', 'B05', 'B08', 'B8A', 'B11', 'Fmask'), 30),
        }
        scenes = list_imported(ROOT)
        self.assertTrue(set(expected).issubset({scene['source'] for scene in scenes}))
        for scene in scenes:
            with self.subTest(scene=scene['scene_id']):
                self.assertTrue(scene['acquired_utc'].endswith('Z'))
                scene_dir = (ROOT / scene['manifest']).parent
                actual = {name: band['native_pixel_m'] for name, band in scene['bands'].items()}
                self.assertEqual(actual, expected[scene['source']])
                for name, band in scene['bands'].items():
                    path = scene_dir / band['file']
                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), band['sha256'])
                    self.assertNotIn('?', band['href'])
                    with rasterio.open(path) as raster:
                        self.assertEqual(raster.count, 1)
                        self.assertEqual(raster.res, (actual[name], actual[name]))
                        self.assertEqual(raster.scales[0], band['scale'])
                        self.assertEqual(raster.offsets[0], band['offset'])

    def test_campaign_native_bands_rebuild_legacy_stack_offline(self):
        index = json.loads((ROOT / 'data/coverage/optical_index.json').read_text(encoding='utf8'))
        folder = Path('data/imported') / index[0]['scene_id']
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / folder
            shutil.copytree(ROOT / folder, dest, ignore=shutil.ignore_patterns('scene.tif'))
            meta = json.loads((dest / 'scene.json').read_text(encoding='utf8'))
            result = import_scene(Path(tmp), 's2', meta['item_id'], meta['bbox_wgs84'])
            self.assertEqual(hashlib.sha256((Path(tmp) / result['tif']).read_bytes()).hexdigest(),
                             meta['crop_sha256'])
            with (dest / 'B02.tif').open('ab') as band:
                band.write(b'invalid')
            with self.assertRaises(ValueError):
                import_scene(Path(tmp), 's2', meta['item_id'], meta['bbox_wgs84'])

    def test_cached_import_verifies_all_files_without_network(self):
        first = list_imported(ROOT)[0]
        result = import_scene(ROOT, first['source'], first['id'], first['bbox_wgs84'])
        self.assertEqual(result, first)


if __name__ == '__main__':
    unittest.main()
