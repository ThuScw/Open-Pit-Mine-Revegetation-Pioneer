import datetime as dt
import unittest

from product_availability import available_date, combined_availability, product_availability
from seasonal import make_outlook


def season(year, peak, available=None):
    return [{'date': f'{year}-{month}-15', 'ndvi': peak,
             'available_at': available or f'{year}-{month}-16T01:00:00Z'} for month in ('06', '08')]


def run(result, months, year):
    return next(row for group in result['backtests'] if group['months'] == months
                for row in group['runs'] if row['target_year'] == year)


class ProductAvailabilityTests(unittest.TestCase):
    def test_archive_uses_later_evidence_and_beijing_day(self):
        meta = {'datetime': '2021-08-09T03:00:00Z', 'product_generation_time': '2022-08-09T16:30:00Z',
                'catalog_created': '2022-08-09T14:30:00Z'}
        item = product_availability(meta, archived=True)
        self.assertEqual(item['available_at'], '2022-08-09T16:30:00Z')
        self.assertEqual(item['available_basis'], 'archive_catalog_and_generation')
        self.assertEqual(available_date(item), dt.date(2022, 8, 10))
        meta['catalog_created'] = '2022-08-11T00:00:00Z'
        self.assertEqual(product_availability(meta, archived=True)['available_at'], meta['catalog_created'])

    def test_safe_version_and_verified_hls_release(self):
        original = {'datetime': '2018-08-02T02:46:04Z', 'source': 's2',
                    'item_id': 'S2A_MSIL2A_20180802T023551_N0500_R089_T51TWG_20230731T124838',
                    'catalog_datetime': '2018-08-02T02:35:51Z'}
        self.assertEqual(product_availability(original)['available_at'], '2023-07-31T12:48:38Z')
        published = dict(original, catalog_published_utc='2023-08-01T01:00:00Z')
        self.assertEqual(product_availability(published)['available_at'], published['catalog_published_utc'])
        hls = {'source': 'hls-l30', 'datetime': '2025-08-14T02:22:15Z',
               'hls_processing_utc': '2025-08-15T02:00:00Z', 'catalog_revision_utc': '2025-08-16T20:00:00Z',
               'downloaded_utc': '2026-12-05T09:00:00Z'}
        self.assertEqual(available_date(product_availability(hls)), dt.date(2025, 8, 17))
        hls.pop('catalog_revision_utc')
        self.assertEqual(product_availability(hls)['available_basis'], 'local_import_confirmation')
        self.assertEqual(product_availability(hls)['available_at'], hls['downloaded_utc'])
        hls.pop('downloaded_utc')
        self.assertIsNone(product_availability(hls)['available_at'])

    def test_mosaic_uses_latest_source_and_propagates_unknown(self):
        first = {'available_at': '2023-07-31T12:48:38Z'}
        second = {'available_at': '2023-08-05T12:48:38Z'}
        self.assertEqual(combined_availability([first, second])['available_at'], second['available_at'])
        self.assertIsNone(combined_availability([first, {}])['available_at'])

    def test_rolls_training_with_catalog_vintages_and_retrospective_targets(self):
        data = [*season(2020, .9, '2023-10-01T00:00:00Z'), *season(2021, .40), *season(2022, .50),
                *season(2023, .95, '2024-04-01T00:00:00Z'), *season(2024, .55), *season(2025, .60),
                {'date': '2022-06-15', 'ndvi': .95, 'available_at': None},
                {'date': '2022-08-17', 'ndvi': .96}]
        result = make_outlook(data, '2025-12-20', require_availability=True)
        first_half = run(result, 6, 2023)
        self.assertEqual(first_half['training_years'], [2021, 2022])
        self.assertAlmostEqual(first_half['upper'], .50)
        self.assertEqual(first_half['actual'], .95)
        self.assertEqual(first_half['actual_basis'], 'retrospective_observation')
        self.assertEqual(run(result, 12, 2024)['training_years'], [2021, 2022])
        self.assertEqual(run(result, 6, 2024)['training_years'], [2020, 2021, 2022])
        self.assertEqual(run(result, 12, 2025)['training_years'], [2020, 2021, 2022, 2023, 2024])

    def test_late_autumn_product_cannot_change_frozen_origin(self):
        data = [row for year in range(2020, 2026) for row in season(year, .40 + .04 * (year - 2020))]
        data += [{'date': f'{year}-10-15', 'ndvi': .30 + .06 * (year - 2020),
                  'available_at': f'{year}-10-16T01:00:00Z'} for year in range(2020, 2026)]
        report_day = '2026-05-01'
        initial = make_outlook(data, report_day, require_availability=True)['forecast']
        last_autumn = {'date': '2025-10-25', 'ndvi': .95, 'available_at': '2026-02-28T17:00:00Z'}
        delayed = make_outlook([*data, last_autumn], report_day, require_availability=True)['forecast']
        self.assertEqual(initial, delayed)
        last_autumn['available_at'] = '2026-02-28T14:00:00Z'
        timely = make_outlook([*data, last_autumn], report_day, require_availability=True)['forecast']
        self.assertNotEqual(initial[0]['estimate'], timely[0]['estimate'])
        self.assertEqual(initial[1], timely[1])


if __name__ == '__main__':
    unittest.main()
