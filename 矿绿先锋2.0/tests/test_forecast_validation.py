from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forecast_validation import _predict, _ranking, transfer_backtest


def observations(year, peak, *, collection='s2', available_date='same'):
    rows = []
    for month in (6, 8, 9):
        day = f'{year}-{month:02d}-10'
        published = day if available_date == 'same' else available_date
        rows.append({'date': day, 'available_at': f'{published}T01:00:00Z' if published else None,
                     'collection': collection, 'ndvi': peak - .02 if month != 8 else peak})
    return rows


def site(key, column, rows, *, kind='reference'):
    west = 123 + column / 100
    east = 123 + (column + 1) / 100
    return {'id': key, 'name': key, 'kind': kind, 'observations': rows,
            'geometry': {'type': 'Polygon', 'coordinates': [[[west, 41.0], [east, 41.0], [east, 41.01],
                                                            [west, 41.01], [west, 41.0]]]}}


class HeldOutObservations:
    def __iter__(self):
        raise AssertionError('留出区观测不得进入拟合')


class TransferValidationTests(unittest.TestCase):
    def test_complete_spatial_holdout_and_duplicate_footprint(self):
        held_out = site('held', 0, HeldOutObservations())
        peers = [site('one', 1, observations(2020, .5) + observations(2021, .6)),
                 site('two', 2, observations(2020, .65) + observations(2021, .7))]
        baseline = _predict(held_out, peers, 2023, 12)
        excluded = [held_out, site('overlap', 0, observations(2020, .97) + observations(2021, .98)),
                    site('engineering', 3, observations(2020, .05) + observations(2021, .06), kind='restoration')]
        self.assertIsNotNone(baseline)
        self.assertEqual(_predict(held_out, peers + excluded, 2023, 12), baseline)
        self.assertEqual(baseline['training_sites'], ['one', 'two'])

    def test_post_origin_unavailable_and_unaccepted_records_cannot_affect_fit(self):
        held = site('held', 0, [])
        peers = [site('one', 1, observations(2020, .5) + observations(2021, .6)),
                 site('two', 2, observations(2020, .65) + observations(2021, .7))]
        unused = (observations(2022, .99, available_date='2025-01-01') + observations(2022, .95, available_date=None) +
                  observations(2022, -.4, collection='hls-s30') + observations(2023, 1.0))
        edited = [{**peer, 'observations': peer['observations'] + unused} for peer in peers]
        for lead in (6, 12):
            with self.subTest(lead=lead):
                expected = _predict(held, peers, 2023, lead)
                self.assertEqual(_predict(held, edited, 2023, lead), expected)
                self.assertEqual(expected['training_years'], [2020, 2021])
                self.assertEqual(expected['training_site_year_samples'], 4)

    def test_relative_lag_ranks_and_counts_use_completed_years(self):
        sites = []
        for column in range(4):
            rows = []
            for year in (2019, 2020, 2021, 2022, 2023, 2024):
                rows.extend(observations(year, .30 + column * .1 + (year - 2019) * .005))
            sites.append(site(str(column), column, rows))
        result = transfer_backtest(sites, '2023-08-31')
        self.assertIn('独立工程', result['scope'])
        for lead in result['results']:
            self.assertEqual(lead['years'], [2021, 2022, 2023])
            self.assertEqual(lead['independent_year_count'], 3)
            self.assertEqual(lead['evaluated_site_years'], 12)
            self.assertEqual(lead['lagging']['ranked_years'], 3)
            self.assertEqual(lead['lagging']['hits'] + lead['lagging']['misses'], 6)
            self.assertTrue(all(fold['site_id'] not in fold['training_sites'] for fold in lead['folds']))
            self.assertTrue(all(max(fold['training_years']) < fold['target_year'] for fold in lead['folds']))

    def test_pair_can_rank_but_a_single_reference_cannot(self):
        rows = [{'site_id': 'west', 'prediction': .8, 'actual_peak_ndvi': .4},
                {'site_id': 'east', 'prediction': .6, 'actual_peak_ndvi': .7}]
        self.assertIsNone(_ranking(2025, rows[:1]))
        ranking = _ranking(2025, rows)
        self.assertEqual(ranking['hits'], [])
        self.assertEqual(ranking['misses'], ['west'])
        self.assertEqual(ranking['false_alerts'], ['east'])


if __name__ == '__main__':
    unittest.main()
