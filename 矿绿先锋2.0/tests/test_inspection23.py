import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inspection23 import campaign_statistics, design_estimate, get_row, handle_get, handle_post, initialize, insert, rows
from server import App, Handler, ThreadingHTTPServer


ZONE = 'south-w500-e3000'
FIXED = 'b35897b5f30200561d12df7a'


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(state=self.tmp.name)
        self.scope = {'zone_id': ZONE, 'period_id': FIXED}

    def get(self, action, params=None):
        return handle_get(self.app, action, params)

    def post(self, endpoint, **kwargs):
        return handle_post(self.app, endpoint, kwargs)

    def candidates(self):
        data = self.get('patches', self.scope)
        return [row['properties'] for row in data['features'] if row['properties']['category'] == 'decrease']

    def test_catalog_reproduces_published_candidate_areas_and_missing_frame(self):
        summary = self.get('summary')
        periods = summary['periods']
        self.assertEqual(len(periods), 172)
        self.assertEqual(sum(row['status'] == 'available' for row in periods), 153)
        self.assertEqual(sum(row['candidate_count'] for row in periods), 1041)
        self.assertEqual(summary['validation_status'], 'awaiting_independent_field_records')
        product = self.get('patches', {**self.scope, 'include_frame': '1'})
        self.assertAlmostEqual(product['period']['increase_candidate_ha'], 20.2077348, places=5)
        self.assertAlmostEqual(product['period']['decrease_candidate_ha'], 15.9104301, places=5)
        self.assertAlmostEqual(product['period']['unsupported_ha'], 5.7729792, places=5)
        self.assertAlmostEqual(sum(row['properties']['area_ha'] for row in product['frame']),
                               product['period']['observed_ha'], places=5)
        self.assertEqual(product['period']['population_by_stratum'], {'candidate': 64, 'no_candidate': 42})
        missing = next(row for row in periods if row['status'] == 'insufficient_observations')
        missing_product = self.get('patches', {**missing, 'include_frame': '1'})
        self.assertEqual(missing_product['period']['candidate_count'], 0)
        self.assertEqual(missing_product['frame'], [])
        self.assertTrue(all(row['properties']['category'] == 'unsupported' for row in missing_product['features']))
        candidate = next(row for row in self.candidates() if row['parents'])
        trace = self.get('patch', {**self.scope, 'id': candidate['occurrence_id'], 'version_id': candidate['version_id']})
        self.assertEqual(trace['feature']['properties']['patch_id'], candidate['patch_id'])
        self.assertGreater(len(trace['history']), 1)

    def test_multiple_evaluations_preserve_snapshot_and_review_progress(self):
        first, second, *_ = self.candidates()
        def create(candidate):
            return self.post('reviews', **self.scope, occurrence_id=candidate['occurrence_id'], version_id=candidate['version_id'])
        reviews = [create(first), create(second)]
        self.assertEqual(len({row['id'] for row in reviews}), 2)
        self.assertEqual(create(first)['id'], reviews[0]['id'])
        review = reviews[0]
        base = {'date': '2026-12-08', 'observer': '测试员', 'observation': '隔离测试观察现象',
                'evidence': 'TEST', 'conclusion': 'uncertain'}
        with self.assertRaises(ValueError):
            self.post('reviews/' + review['id'], **base, version=1, action='revisit')
        def step(action):
            return self.post('reviews/' + review['id'], **base, version=review['version'], action=action)
        review = step('observe')
        self.assertEqual(review['status'], 'observed')
        with self.assertRaises(RuntimeError):
            self.post('reviews/' + review['id'], **base, version=1, action='field_check')
        review = step('field_check')
        review = step('revisit')
        self.assertEqual(review['status'], 'revisited')
        self.assertEqual(review['evidence_snapshot'], reviews[0]['evidence_snapshot'])
        self.assertEqual(self.get('summary', {'zone_id': ZONE})['progress']['records_with_revisits'], 1)
        self.assertNotIn('events', self.get('summary')['reviews'][0])
        for action in ('dispatch','treat','close','survey','recheck'):
            with self.assertRaises(ValueError):
                step(action)
        with self.assertRaises(ValueError):
            self.post('reviews/' + review['id'], **base, version=review['version'], action='field_check', assignee='forbidden')

    def test_actual_unit_is_linked_by_polygon_intersection(self):
        product = self.get('patches', self.scope)
        row = next(item for item in product['features'] if item['properties']['category'] == 'decrease')
        as_built = {'id':'TEST-UNIT','phase_id':'PRIVATE-PHASE','name':'测试小班','geometry_stage':'as_built',
                    'source_id':'BOUNDARY-SOURCE','owner':'PRIVATE-OWNER','responsibility':'PRIVATE-RESPONSIBILITY',
                    'geometry':row['geometry']}
        with patch('engineering23.handle_get', return_value={'units': [as_built]}):
            props = row['properties']
            result = self.get('patches', {**self.scope, 'unit_id':'TEST-UNIT'})
            clip = next(item['properties']['unit_overlaps'][0] for item in result['features']
                        if item['properties']['occurrence_id'] == props['occurrence_id'])
            self.assertAlmostEqual(clip['area_ha'], props['area_ha'], places=5)
            summary = result['unit_summary']
            self.assertAlmostEqual(summary['analysis_ha'] + summary['out_of_support_ha'], summary['unit_total_ha'], places=5)
            self.assertAlmostEqual(summary['observed_ha'] + summary['unsupported_ha'], summary['analysis_ha'], places=5)
            self.assertAlmostEqual(summary['decrease_candidate_ha'], props['area_ha'], places=5)
            self.assertEqual(clip['boundary_source_id'], 'BOUNDARY-SOURCE')
            self.assertEqual(summary['boundary_source_id'], 'BOUNDARY-SOURCE')
            self.assertEqual(set(clip), {'unit_id','name','boundary_source_id','geometry_version','area_ha','fraction_of_design_patch','geometry'})
            patch_detail = self.get('patch', {**self.scope,'id':props['occurrence_id'],'version_id':props['version_id']})
            review = self.post('reviews', **self.scope, occurrence_id=props['occurrence_id'], version_id=props['version_id'], unit_id='TEST-UNIT')
            self.assertEqual(review['unit_id'], 'TEST-UNIT')
            self.assertEqual(review['unit_binding']['geometry_version'], clip['geometry_version'])
            self.assertEqual(review['unit_binding']['boundary_source_id'], 'BOUNDARY-SOURCE')
            self.assertEqual(self.get('summary')['reviews'][0]['unit_binding']['geometry_version'], clip['geometry_version'])
            for public in (result, patch_detail, review, self.get('summary')):
                serialized = json.dumps(public)
                for name in ('phase_id', 'owner', 'responsibility', 'PRIVATE-'):
                    self.assertNotIn(name, serialized)

    def test_probability_weights_response_holdout_and_blind_export(self):
        campaign = self.post('campaigns', **self.scope, label='隔离测试抽样', counts={'candidate': 2, 'no_candidate': 2})
        with self.assertRaises(RuntimeError):
            self.post('campaigns', **self.scope, label='重复抽样', counts={'candidate': 2, 'no_candidate': 2})
        entry = self.get('campaigns/' + campaign['id'])
        self.assertIsNone(entry['statistics']['estimates'])
        blind = self.get('campaigns/' + campaign['id'] + '/blind')
        self.assertEqual(len(blind['features']), 4)
        self.assertTrue(all(set(row['properties']) == {'sample_unit_id','area_ha'} for row in blind['features']))
        for index, sample in enumerate(entry['samples']):
            self.assertAlmostEqual(sample['inclusion_probability'], 2 / campaign['population'][sample['stratum']])
            positive = index % 2 == 0
            self.post('samples/' + sample['id'], version=sample['version'], outcome='positive' if positive else 'negative',
                      date='2026-12-08', observer='盲判员', evidence=f'TEST-{index}', person_hours=1,
                      independent=True, whole_unit_verified=True, reference_before_date='2021-07-17',
                      reference_after_date='2025-07-11', change_area_ha=sample['area_ha'] / 2 if positive else None)
        result = self.get('campaigns/' + campaign['id'])['statistics']
        estimates = result['estimates']
        self.assertEqual(result['status'], 'estimated')
        self.assertAlmostEqual(estimates['precision']['estimate'], .5)
        self.assertAlmostEqual(estimates['recall']['estimate'], 64 / (64 + 42))
        self.assertAlmostEqual(estimates['missed_positive_units']['estimate'], 21.0)
        self.assertIsNotNone(estimates['recall']['ci95'])
        self.assertEqual(result['person_hours'], 4)
        self.assertEqual(result['change_sample_units'], 2)
        self.assertFalse(App(state=Path(self.tmp.name) / 'state_demo').state.samefile(self.app.state))
        demo = handle_get(App(state=Path(self.tmp.name) / 'state_demo'), 'summary', {})
        self.assertEqual(demo['validation_status'], 'demonstration')
        self.assertEqual(demo['campaigns'], [])

    def test_exact_census_and_sparse_interval_status(self):
        num = lambda row: row['truth']
        den = lambda row: 1
        census = design_estimate([(2, 1, [{'truth':True}, {'truth':False}])], num, den)
        self.assertEqual(census['ci95'], [.5,.5])
        unobserved = design_estimate([(20, 10, [{'truth':False}, {'truth':False}])], num, den)
        self.assertEqual(unobserved['estimate'], 0)
        self.assertIsNone(unobserved['ci95'])
        undefined = design_estimate([(2, 1, [{'truth':False}, {'truth':False}])], num, num)
        self.assertEqual(undefined['interval_status'], 'zero_estimated_denominator')
        self.assertIsNone(undefined['estimate'])

    def test_qualified_on_demand_pair_yields_geometries_and_a_valid_frame(self):
        pairs = self.get('pairs')
        self.assertEqual(pairs['count'], 4329)
        self.assertEqual(sum(row['preset'] for row in pairs['pairs']), 153)
        key = 'b72417e52d12eebbda8f0c65'
        indexed = next(row for row in pairs['pairs'] if row['period_id'] == key)
        self.assertFalse(indexed['preset'])
        product = self.get('patches', {'period_id':key,'zone_id':ZONE,'include_frame':'1'})
        period = product['period']
        self.assertEqual(period['status'], 'available')
        self.assertAlmostEqual(period['common_land_ha'], indexed['common_land_ha'], places=5)
        self.assertAlmostEqual(sum(row['properties']['area_ha'] for row in product['frame']), period['observed_ha'], places=5)
        self.assertEqual(len({row['properties']['sample_unit_id'] for row in product['frame']}), len(product['frame']))
        self.assertEqual(len(product['features']), 21)
        target = next(row['properties'] for row in product['features'] if row['properties']['route'] == 'observe')
        feature = self.get('patch', {'period_id':key,'id':target['occurrence_id'],'version_id':target['version_id']})
        self.assertEqual(feature['feature']['properties']['version_id'], target['version_id'])
        for row in product['features']:
            props = row['properties']
            used = {props['before_date'], props['after_date']}
            for proof in props.get('independent_repetitions', []):
                self.assertFalse(proof['shares_primary_overpass'])
                dates = {proof['before_date'], proof['after_date']}
                self.assertTrue(used.isdisjoint(dates))
                used.update(dates)

    def test_concurrency_preserves_one_review_per_version_and_unique_sample_units(self):
        candidate = self.candidates()[0]
        def queue(_):
            return self.post('reviews', **self.scope, occurrence_id=candidate['occurrence_id'], version_id=candidate['version_id'])
        def draw(_):
            try:
                return self.post('campaigns', **self.scope, label='并发测试', counts={'candidate':2,'no_candidate':2})
            except RuntimeError:
                return None
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(len({review['id'] for review in workers.map(queue, range(6))}), 1)
            campaigns = [item for item in workers.map(draw, range(4)) if item]
        self.assertEqual(len(campaigns), 1)
        result = self.get('campaigns/' + campaigns[0]['id'])
        self.assertEqual(len({row['sample_unit_id'] for row in result['samples']}), 4)
        complete = {'candidate': 2, 'no_candidate': 2}
        with self.app.db() as db:
            raw = get_row(db, 'campaign', campaigns[0]['id'])
            samples = rows(db, 'sample', raw['id'])
        pretend = [{**row, 'visits':[{'person_hours':1,'outcome':'positive','change_area_ha':.01}]} for row in samples]
        demo = campaign_statistics({**raw,'mode':'demo'}, pretend)
        self.assertEqual(demo['completed'], complete)
        self.assertIsNone(demo['estimates'])
        pretend[0]['visits'] = [{'person_hours':1,'outcome':'unknown'}]
        partial = campaign_statistics(raw, pretend)
        self.assertEqual(partial['status'], 'awaiting_complete_sample')
        self.assertIsNone(partial['estimates'])

    def test_legacy_evidence_is_read_only_and_legacy_directives_are_private(self):
        candidate = self.get('patches', self.scope)['features'][0]
        props = candidate['properties']
        old = {'id':'OLD-RECORD','version':5,'status':'closed',**self.scope,
               'patch_id':props['patch_id'],'occurrence_id':props['occurrence_id'],'route':'observe',
               'created':'2026-12-08','version_id':props['version_id'],'candidate':candidate,
               'unit_id':'EVAL-AREA','unit_binding':{'geometry_version':'FROZEN','area_ha':.2,'name':'试验评估范围'},
               'operator':'PRIVATE_PERSON','due_date':'2030-01-01',
               'history':[{'action':'dispatch','date':'2026-12-08','assignee':'PRIVATE_RECIPIENT','note':'PRIVATE_DIRECTIVE'},
                          {'action':'survey','date':'2026-12-09','outcome':'confirmed','note':'PRIVATE_FIELD_NOTE','evidence':'PRIVATE_REFERENCE'},
                          {'action':'treat','date':'2026-12-10','note':'PRIVATE_TREATMENT'}]}
        with self.app.db() as db:
            initialize(db)
            insert(db,'task',ZONE,'old',old)
            insert(db,'task',ZONE,'pending',{**old,'id':'OLD-PRIVATE','history':old['history'][:1]})
            insert(db,'effort',ZONE,'private-effort',{'id':'OLD-EFFORT','version':1,'group_id':'PRIVATE_EFFORT'})
        summary = self.get('summary')
        self.assertEqual([item['id'] for item in summary['reviews']], ['OLD-RECORD'])
        self.assertNotIn('tasks',summary)
        self.assertNotIn('history_comparisons',summary)
        detail = self.get('reviews/OLD-RECORD')
        self.assertTrue(detail['legacy_evidence'])
        self.assertEqual(detail['unit_binding']['geometry_version'],'FROZEN')
        self.assertEqual(detail['events'], [{'action':'field_check','date':'2026-12-09',
                                              'legacy_finding':'原记录标记异常','reference_available':True}])
        serialized = json.dumps({'summary':summary,'detail':detail},ensure_ascii=False)
        for field in ('PRIVATE_', 'assignee', 'due_date', 'dispatch', 'treat'):
            self.assertNotIn(field, serialized)
        with self.assertRaises(ValueError):
            self.get('reviews/OLD-PRIVATE')
        with self.assertRaises(ValueError):
            self.post('reviews/OLD-RECORD', action='field_check',conclusion='uncertain',version=5)
        for endpoint in ('tasks', 'tasks/OLD-RECORD', 'effort'):
            with self.assertRaises(ValueError):
                self.post(endpoint, action='dispatch')
        with self.app.db() as db:
            self.assertEqual(get_row(db,'task','OLD-RECORD'),old)
            self.assertEqual(get_row(db,'effort','OLD-EFFORT')['group_id'],'PRIVATE_EFFORT')

    def test_old_blind_protocol_is_reported_separately(self):
        period = self.get('patches', self.scope)['period']
        old = {'id':'OLD-CAMPAIGN','version':1,**self.scope,'frame_version':period['frame_version'],
               'created':'2026-12-08','period':period,'protocol':'west-pit-observed-grid-block-audit-v1',
               'mode':'work','label':'PRIVATE_OPERATION','seed':'11','population':{'alert':66,'no_alert':41},
               'counts':{'alert':2,'no_alert':2}}
        with self.app.db() as db:
            initialize(db)
            insert(db,'campaign',ZONE,period['frame_version'],old)
        archived = self.get('campaigns/OLD-CAMPAIGN')
        self.assertEqual(archived['statistics']['status'],'historical_protocol')
        self.assertNotIn('PRIVATE_OPERATION',json.dumps(archived))
        current = self.post('campaigns', **self.scope, label='当前口径', counts={'candidate':2,'no_candidate':2})
        self.assertIsNotNone(current['seed'])

    def test_live_pro_api_supplies_real_product(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.app = self.app
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        URL = f'http://127.0.0.1:{server.server_port}/api/pro/inspection/patches?zone_id={ZONE}&period_id={FIXED}'
        opener = build_opener(ProxyHandler({}))
        with opener.open(URL, timeout=8) as response:
            result = json.load(response)
        self.assertEqual(result['period']['candidate_count'], 38)
        self.assertEqual(len(result['features']), 39)
        for path in ('tasks','tasks/OLD-RECORD','effort'):
            forbidden = f'http://127.0.0.1:{server.server_port}/api/pro/inspection/{path}'
            request = Request(forbidden, data=b'{"action":"dispatch"}', headers={'X-Ecology-Token': self.app.token})
            with self.assertRaises(HTTPError) as raised:
                opener.open(request,timeout=8)
            self.assertIn(raised.exception.code, (400,404,410))


if __name__ == '__main__':
    unittest.main()
