import json
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from urllib.request import Request, urlopen

from engineering23 import TABLES, base_data, handle_get, handle_post
from server import App, Handler


ROOT = Path(__file__).resolve().parents[1]


class EngineeringEvidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.work = App(ROOT, home / 'state')
        self.demo = App(ROOT, home / 'state_demo')

    def demo_as_local(self):
        seed = base_data(self.demo)
        records = {key: [item for item in seed[key] if item['id'].startswith('demo-')] for key in TABLES}
        return json.loads(json.dumps(records).replace('demo-', 'test-'))

    def load_demo_records_into_work(self):
        records = self.demo_as_local()
        result = handle_post(self.work, 'import', {'mode': 'work', 'records': records})
        self.assertEqual(result['count'], sum(len(value) for value in records.values()))
        return records

    def test_official_design_and_historical_evidence_remain_separate(self):
        data = handle_get(self.work, 'summary', {})
        self.assertEqual(len(data['zones']), 8)
        self.assertFalse(any(zone['acceptance_eligible'] for zone in data['zones']))
        self.assertEqual(data['ledger'], [])
        archive = {item['id']: item for item in data['archives']}
        self.assertEqual(archive['a21-greening']['quantity'], 15.0818)
        self.assertEqual(archive['a21-soil']['quantity'], 320712)
        self.assertEqual(archive['a22-rehab']['phase_id'], 'phase-2022')
        self.assertEqual(next(row['design_area_ha'] for row in data['phases'] if row['id'] == 'phase-2024'), 200)
        self.assertEqual(next(row['assessment_status'] for row in data['policies'] if row['id'] == 'hj1272-a4'), 'missing_inputs')
        west = handle_get(self.work, 'summary', {'zone_id': 'west-28-5', 'phase_id': 'phase-2024'})
        self.assertEqual(west['zones'][0]['planting_ha'], 20.423)
        self.assertEqual(west['zones'][0]['ancillary_ha'], 2.8988)
        self.assertEqual(west['archives'], [])

    def test_area_reconciliation_exclusions_and_overlap(self):
        self.load_demo_records_into_work()
        data = handle_get(self.work, 'summary', {'zone_id':'west-28-5', 'phase_id':'test-phase'})
        planted = next(x for x in data['ledger'] if x['id'] == 'test-tree-ha')
        self.assertEqual(planted['effective_quantity'], 0.87)
        self.assertAlmostEqual(planted['completion_pct'], 100 * 0.8 / .87, places=5)
        self.assertEqual(planted['signature_status'], 'signed')
        self.assertGreater(planted['spatial']['actual_in_exclusions_ha'], 0)
        self.assertGreater(planted['spatial']['actual_without_signed_ha'], 0)
        tending = next(x for x in data['reconciliation'] if x['measure'] == 'tending')
        self.assertGreater(tending['overlap_ha']['actual'], 0.2)
        self.assertLess(tending['union_ha']['actual'], tending['sum_before_merge_ha']['actual'])
        self.assertIsNone(tending['union_ha']['signed'])
        self.assertEqual(tending['spatial_missing_counts']['signed'], 2)
        self.assertIsNone(data['cross_measure'][0]['balance']['spatial_actual_pct'])
        rates = data['restoration_rates'][0]
        self.assertGreater(rates['forest_grass_recovery_pct'], rates['forest_grass_coverage_pct'])
        self.assertGreater(rates['excluded_from_greening_ha'], 0)
        self.assertAlmostEqual(rates['forest_grass_coverage_pct'], rates['forest_grass_ha'] / rates['responsibility_ha'] * 100, places=3)

    def test_known_and_unknown_counts_and_references_keep_their_denominators(self):
        self.load_demo_records_into_work()
        data = handle_get(self.work, 'summary', {'zone_id': 'west-28-5'})
        tree = next(x for x in data['vegetation'] if x['id'] == 'test-ob-a')
        self.assertEqual(tree['known_count'], 18)
        self.assertAlmostEqual(tree['survival_known_pct'], 1600 / 18, places=6)
        self.assertEqual((tree['survival_lower_pct'], tree['survival_upper_pct']), (80, 90))
        self.assertEqual(tree['alive_density_per_ha'], 1600)
        herb = next(x for x in data['vegetation'] if x['id'] == 'test-ob-herb')
        self.assertIsNone(herb['survival_known_pct'])
        self.assertEqual((herb['surveyed_area_m2'], herb['plot_area_m2']), (1, 100))
        self.assertEqual(data['target_results'][0]['status'], 'unknown_individuals_affect_result')
        matched = next(row for row in data['comparisons'] if row['kind'] == 'matched_reference')
        self.assertEqual(matched['target_cover_delta_pp'], -7)
        self.assertEqual(matched['comparison_survey_id'], 'test-ob-ref')

    def test_import_is_atomic_and_rejects_stale_or_mislabelled_evidence(self):
        records = self.demo_as_local()
        records['measurements'][0]['signed_source_id'] = 'test-approval'
        with self.assertRaisesRegex(ValueError, 'signature'):
            handle_post(self.work, 'import', {'records': records})
        self.assertEqual(handle_get(self.work, 'summary', {})['units'], [])
        self.load_demo_records_into_work()
        measurement = handle_get(self.work, 'records', {})['records']['measurements'][0]
        saved = handle_post(self.work, 'measurements', {**measurement, 'notes': '计量表与竣工图已核对'})
        self.assertEqual(saved['saved'][0]['version'], 2)
        with self.assertRaisesRegex(ValueError, '版本冲突'):
            handle_post(self.work, 'measurements', measurement)
        units = handle_get(self.work, 'units', {'zone_id': 'west-28-5'})['units']
        current = next(u for u in units if u['id'] == 'test-a')
        incompatible = {**current, 'zone_id': 'east-end'}
        with self.assertRaisesRegex(ValueError, '同批更新关联记录'):
            handle_post(self.work, 'units', incompatible)

    def test_demo_and_work_are_separate(self):
        a = handle_get(self.demo, 'summary', {})
        b = handle_get(self.work, 'summary', {})
        self.assertEqual((a['mode'], b['mode']), ('demo','work'))
        self.assertEqual(len(a['units']), 2)
        self.assertEqual(len(b['units']), 0)
        with self.assertRaisesRegex(ValueError, '工作区不一致'):
            handle_post(self.work, 'import', {'mode':'demo', 'records': {'units': [a['units'][0]]}})
        with self.assertRaisesRegex(ValueError, '演示编号'):
            handle_post(self.work, 'units', a['units'][0])
        self.load_demo_records_into_work()
        self.assertEqual(set(row['id'] for row in handle_get(self.demo, 'units', {})['units']), {'demo-a','demo-b'})
        one = handle_get(self.demo, 'summary', {'unit_id':'demo-b'})
        self.assertEqual([row['id'] for row in one['units']], ['demo-b'])
        self.assertEqual([row['id'] for row in one['ledger']], ['demo-tending-b'])
        self.assertEqual([row['zone_id'] for row in one['zones']], ['west-28-5'])
        self.assertEqual(one['vegetation'], [])
        with self.assertRaisesRegex(ValueError, '同一分区和期次'):
            handle_get(self.demo, 'summary', {'unit_id':'demo-b','zone_id':'east-end'})

    def test_zero_cover_and_denominator_gaps(self):
        records = self.demo_as_local()
        rates = records['scopes'][0]
        rates['vegetated_geometry'] = None
        rates['vegetation_status'] = 'verified_zero'
        rates['exclusions'][0]['geometry'] = rates['greening_geometry']
        handle_post(self.work, 'import', {'records': records})
        row = handle_get(self.work, 'summary', {})['restoration_rates'][0]
        self.assertEqual(row['forest_grass_ha'], 0)
        self.assertEqual(row['forest_grass_coverage_pct'], 0)
        self.assertEqual(row['eligible_greening_ha'], 0)
        self.assertIsNone(row['forest_grass_recovery_pct'])

    def test_concurrent_version_updates_allow_only_one_save(self):
        self.load_demo_records_into_work()
        row = handle_get(self.work, 'records', {})['records']['measurements'][0]

        def update(note):
            try:
                handle_post(self.work, 'measurements', {**row, 'notes': note})
            except ValueError as error:
                self.assertIn('版本冲突', str(error))
                return False
            return True

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(update, ('复核一', '复核二'))), [False, True])
        with self.work.db() as db:
            saved = db.execute('SELECT version FROM engineering23_records WHERE category=? AND id=?',
                               ('measurements', row['id'])).fetchone()
            self.assertEqual(saved[0], 2)

    def test_hj_a4_uses_relative_cover_change_and_the_standard_cutoffs(self):
        records = self.demo_as_local()
        baseline = {'phase_id':'test-phase', 'unit_id':'test-a', 'scope':'同一固定植被覆盖范围',
                    'scope_source_id':'test-approval', 'eligible_vegetated_ha':0.4, 'coverage_unit':'pct',
                    'season_window':'每年六月至九月', 'method':'相同现场分层协议的整季平均盖度',
                    'baseline_source_id':'test-field', 'assessment_source_id':'test-field',
                    'baseline_start_date':'2024-06-01', 'baseline_end_date':'2024-09-30',
                    'assessment_start_date':'2025-06-01', 'assessment_end_date':'2025-09-30'}
        cases = [(40,42,10), (40,41,8), (40,39.98,6), (40,39.97,0), (0,25,None)]
        records['policy_metrics'] = [{**baseline, 'id':f'test-a4-{i}', 'baseline_coverage_pct':before,
                                     'assessment_coverage_pct':after} for i,(before,after,_) in enumerate(cases)]
        handle_post(self.work, 'import', {'records': records})
        data = handle_get(self.work, 'summary', {'zone_id':'west-28-5', 'phase_id':'test-phase'})
        evaluations = data['policy_evaluations']
        self.assertEqual([row['score'] for row in evaluations], [score for _,_,score in cases])
        self.assertEqual(evaluations[0]['relative_change_pct'], 5)
        self.assertEqual(evaluations[-1]['assessment_status'], 'zero_baseline')
        self.assertEqual(next(p['assessment_status'] for p in data['policies'] if p['id'] == 'hj1272-a4'), 'separate_records')

    def test_normal_http_routes_serve_and_save_evidence(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            server.app = self.work
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f'http://127.0.0.1:{server.server_port}'
            try:
                source = dict(self.demo_as_local()['sources'][0], kind='field')
                body = json.dumps(source, ensure_ascii=False).encode('utf-8')
                request = Request(url + '/api/pro/field/sources', data=body, headers={
                    'X-Ecology-Token': self.work.token, 'Content-Type': 'application/json',
                })
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(json.load(response)['count'], 1)
                with urlopen(url + '/api/pro/field/summary', timeout=5) as response:
                    self.assertIn(source['id'], [row['id'] for row in json.load(response)['sources']])
                with urlopen(url + '/engineering23.js', timeout=5) as response:
                    self.assertIn(b'export async function mountFieldObservations', response.read())
                with urlopen(url + '/engineering23.css', timeout=5) as response:
                    self.assertIn('text/css', response.headers['Content-Type'])
            finally:
                server.shutdown()
                thread.join()

    def test_contract_links_apply_to_the_named_measure_and_batch(self):
        records = self.demo_as_local()
        src = dict(records['sources'][0], id='test-contract', kind='contract')
        records['sources'].append(src)
        policy = {'id':'test-tend-clause', 'source_id':'test-contract', 'batch_id':'test-batch',
                  'clause':'管护合同第2条', 'rule':'同一新植批次分三次复查', 'due_date':'2027-12-05'}
        records['policies'] = [policy]
        handle_post(self.work, 'import', {'records':records})
        data = handle_get(self.work, 'summary', {'zone_id':'west-28-5', 'phase_id':'test-phase'})
        rule = next(row for row in data['policies'] if row['id'] == 'test-tend-clause')
        self.assertEqual((rule['unit_id'], rule['measure'], rule['batch_id']), ('test-a','planting','test-batch'))
        mismatched = {**rule, 'unit_id':'test-b'}
        with self.assertRaisesRegex(ValueError, '同一小班及措施'):
            handle_post(self.work, 'policies', mismatched)

    def test_grass_cross_season_tracks_target_cover_and_bare_overlap(self):
        records = self.demo_as_local()
        def box(west, south, east, north):
            return {'type':'Polygon', 'coordinates':[[[west, south],[east, south],[east,north],[west,north],[west,south]]]}
        records['plots'][0]['geometry'] = box(123.86156, 41.84249, 123.86182, 41.84272)
        grass = records['surveys'][-1]
        grass.update(surveyed_area_m2=100, target_cover_pct=30, community_type='mixed',
                     bare_geometry=box(123.86157, 41.84250, 123.86167, 41.84260))
        records['surveys'].append({**grass, 'id':'test-grass-fall', 'date':'2025-09-21', 'season':'autumn',
                                   'target_cover_pct':15, 'bare_geometry':box(123.86162, 41.84252, 123.86171, 41.84262)})
        handle_post(self.work, 'import', {'records':records})
        data = handle_get(self.work, 'summary', {'zone_id':'west-28-5'})
        pair = next(row for row in data['comparisons'] if row['kind']=='cross_season_repeat')
        self.assertEqual(pair['target_cover_retention_pct'], 50)
        self.assertEqual(pair['comparison_season'], 'summer')
        self.assertGreater(pair['persistent_bare_m2'], 0)


if __name__ == '__main__':
    unittest.main()
