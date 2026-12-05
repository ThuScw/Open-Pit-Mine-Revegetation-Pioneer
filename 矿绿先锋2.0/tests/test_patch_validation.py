import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from greening_pixels import PROCESSING_VERSION
from patch_validation import PROTOCOL, validate_patches
from test_pixels import rectangle, write_tiff


def feature(zone, geometry, category=None):
    properties = {'zone_id': zone, 'role': 'scope' if category is None else 'truth'}
    if category is not None:
        properties['category'] = category
    return {'type': 'Feature', 'geometry': geometry, 'properties': properties}


class PatchValidationTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.plot = {'id': 'P1', 'version': 1, 'geometry': rectangle(500000, 4649920, 500080, 4650000)}
        self.calibration = {'min_patch_ha': 0}
        stamps = ['2025-06-01T02:30:00Z', '2025-06-02T02:30:00Z', '2025-06-03T02:30:00Z']
        self.scenes = []
        for index, columns in enumerate(([2000, 2000, 9000, 2000], [9000, 2000, 2000, 2000],
                                        [9000, 9000, 2000, 2000])):
            red = np.full((4, 4), 2000, dtype=np.uint16)
            nir = np.tile(np.array(columns, dtype=np.uint16), (4, 1))
            scl = np.full_like(red, 4)
            if index == 2:
                nir[0, 0] = 0
            path = write_tiff(self.root / f'S2A_{index}.tif', [red, red, nir, scl], ['red', 'green', 'nir', 'scl'],
                             nodata=0, timestamp=stamps[index])
            self.scenes.append(path)
        self.reference = {'type': 'FeatureCollection', 'properties': {
            'protocol': PROTOCOL, 'processing_version': PROCESSING_VERSION,
            'plot_id': 'P1', 'boundary_version': 1, 'acquired_utc': stamps, 'label_version': 'synthetic-v1',
            'evidence_source': 'Test polygons with fixed coordinates', 'interpreter': 'Test fixture',
            'reviewed_absences': True, 'thresholds': {'transition_fvc': .5, 'exposure_fvc': .2,
                                                    'min_change_pp': 10, 'min_patch_ha': 0},
            'categories': ['gain', 'loss', 'persistent_exposure', 'redegraded']}, 'features': []}

    def evaluate(self, reference):
        return validate_patches(self.root, self.plot, self.scenes, reference, calibration=self.calibration)

    def test_exact_overlap_missing_area_and_independent_zones(self):
        self.reference['features'] = [
            feature('north', rectangle(500000, 4649960, 500080, 4650000)),
            feature('south', rectangle(500000, 4649920, 500080, 4649960)),
            feature('north', rectangle(500000, 4649980, 500010, 4650000), 'gain'),
            feature('north', rectangle(500040, 4649960, 500060, 4650000), 'redegraded'),
            feature('north', rectangle(500000, 4649960, 500010, 4649980), 'loss'),
            feature('south', rectangle(500010, 4649920, 500030, 4649960), 'gain'),
            feature('south', rectangle(500060, 4649920, 500070, 4649960), 'persistent_exposure'),
        ]
        result = self.evaluate(self.reference)
        self.assertEqual(result['status'], 'evaluated')
        self.assertAlmostEqual(result['surveyed_ha'], .64)
        self.assertAlmostEqual(result['common_valid_ha'], .60)
        self.assertAlmostEqual(result['missing_ha'], .04)
        self.assertEqual([zone['zone_id'] for zone in result['zones']], ['north', 'south'])
        gain = result['categories']['gain']
        for key, expected in {'hit_ha': .04, 'miss_ha': .04, 'false_positive_ha': .12, 'truth_missing_ha': .02,
                              'net_area_error_ha': .08, 'hit_rate': .50, 'miss_rate': .50,
                              'false_discovery_rate': .75, 'intersection_over_union': .20}.items():
            self.assertAlmostEqual(gain[key], expected, msg=key)
        self.assertAlmostEqual(result['zones'][1]['categories']['gain']['net_area_error_ha'], 0)
        self.assertAlmostEqual(result['categories']['loss']['miss_ha'], .02)
        self.assertAlmostEqual(result['categories']['persistent_exposure']['hit_ha'], .04)
        self.assertAlmostEqual(result['categories']['redegraded']['hit_ha'], .08)
        json.dumps(result, allow_nan=False)

    def test_all_missing_support_does_not_count_as_miss(self):
        footprint = rectangle(500002, 4649982, 500018, 4649998)
        self.reference['features'] = [feature('z', footprint), feature('z', footprint, 'gain')]
        result = self.evaluate(self.reference)
        self.assertEqual(result['status'], 'no_common_valid_area')
        self.assertAlmostEqual(result['missing_ha'], .0256)
        gain = result['categories']['gain']
        self.assertAlmostEqual(gain['truth_missing_ha'], .0256)
        self.assertEqual(gain['miss_ha'], 0)
        self.assertIsNone(gain['miss_rate'])

    def test_reference_must_match_protocol_and_nonoverlapping_scope(self):
        footprint = rectangle(500002, 4649982, 500018, 4649998)
        self.reference['features'] = [feature('a', footprint), feature('b', footprint)]
        with self.assertRaisesRegex(ValueError, '不能有面积重叠'):
            self.evaluate(self.reference)
        wrong_threshold = copy.deepcopy(self.reference)
        wrong_threshold['properties']['thresholds']['min_change_pp'] = 5
        with self.assertRaisesRegex(ValueError, '阈值'):
            self.evaluate(wrong_threshold)


if __name__ == '__main__':
    unittest.main()
