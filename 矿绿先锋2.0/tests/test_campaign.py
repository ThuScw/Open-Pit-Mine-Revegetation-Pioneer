import csv
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import TestCase, mock

import numpy as np
import rasterio

import narrative
from remote23 import handle_get

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'data/coverage'
PRODUCTS = ROOT/'data/remote23/phenology'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


class CensusTests(TestCase):
    def test_complete_history_consistent_through_plot_and_zone_products(self):
        from server import App
        from collections import Counter
        records=[r for r in read(BASE/'passes.json') if r['source']=='s2']
        with tempfile.TemporaryDirectory() as state:
            app=App(state=state)
            home=app.snapshot()
            example=dict(app.plot('G1'),kind='restoration',id='example',target_fvc=.7)
            self.assertEqual(app.observations(example),[])
            demo=app.green.observations(example,'2026-12-23')['observations']
            self.assertEqual(len(demo),680)
            self.assertTrue(any(o['metrics']['target_area_ha'] for o in demo))
        census=read(BASE/'assessment.json')
        self.assertEqual(home['census']['annual_counts'],census['annual_counts'])
        self.assertEqual(home['census']['ledger_sha256'],hashlib.sha256((BASE/'passes.json').read_bytes()).hexdigest())
        self.assertEqual({r['id'] for r in records},{s['item_id'] for s in home['scenes']})
        self.assertEqual(len(records),677)
        dates=Counter(r['utc'][:10] for r in records)
        self.assertEqual(len(dates),675)
        self.assertEqual({k for k,v in dates.items() if v>1},{'2024-12-08','2024-12-18'})
        photos=read(ROOT/'data/truecolour.json')['scenes']
        self.assertEqual(len({p['id'] for p in photos}),len(records))
        self.assertEqual({(p['date'],p['satellite']) for p in photos},{(r['utc'][:10],r['id'][:3]) for r in records})
        for r in records:
            self.assertTrue(all('native_'+key in r['bands'] for key in ('B02','B03','B04','B05','B08','B8A','B11','SCL')))
        for year,expected in enumerate([68,73,73,72,73,73,74,86,85],2018):
            stats=census['annual_counts'][str(year)]['s2']
            rows=[s for s in home['scenes'] if s['date'].startswith(str(year))]
            self.assertEqual((len(rows),stats['passes'],stats['downloaded']),(expected,)*3)
            self.assertEqual(sum(s['usable'] for s in rows),stats['usable'])
        self.assertEqual(len(app.obs),6*len(records))
        for cell in {r['cell_id'] for r in app.obs}:
            self.assertEqual(Counter(r['date'] for r in app.obs if r['cell_id']==cell),dates)
        study=read(ROOT/'data/xilutian21/assessment.json')
        for zone in study['zones']:
            if zone['eligible']:
                self.assertEqual(Counter(r['date'] for r in zone['observations']),dates)
        from remote23 import Archive
        self.assertEqual(set(Archive(ROOT).scenes),set(dates))
        previews=read(ROOT/'data/remote23/cover_index.json')['observations']
        originals=read(ROOT/'data/xilutian21/fcover/comparison.json')['observations']
        valid={r['id'] for r in records if r['valid']}
        self.assertEqual({r['item_id'] for r in previews+originals},valid)
        additions=[r for r in records if 'planetarycomputer.microsoft.com/' in r['catalog']]
        self.assertEqual((len(additions),sum(bool(r['valid']) for r in additions)),(10,2))
        self.assertTrue(all(r['utc'].startswith('2018') and r['version']=='0212' for r in additions))

    def test_2026_image_dates_and_snow_screening(self):
        from server import App
        records = [r for r in read(BASE/'passes.json') if r['source']=='s2' and r['utc'].startswith('2026')]
        days = {r['utc'][:10] for r in records}
        self.assertEqual(len(days), 85)
        self.assertEqual(max(days), '2026-12-23')
        self.assertTrue(all(r['status']!='missing' for r in records))
        self.assertEqual(sum((r['valid'] or 0)>0 for r in records),63)
        photos = read(ROOT/'data/truecolour.json')
        self.assertEqual({p['date'] for p in photos['scenes'] if p['date'].startswith('2026')},days)
        for photo in photos['scenes']:
            path=ROOT/'web'/photo['url'].lstrip('/')
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),photo['sha256'])
        self.assertGreater(next(r for r in photos['scenes'] if r['date']=='2026-12-20')['snow'],80)
        index = read(ROOT/'data/remote23/cover_index.json')
        latest = index['time_pairs'][0]
        self.assertEqual((latest['before_date'],latest['after_date']),('2025-10-19','2026-10-19'))
        self.assertEqual(latest['scopes']['south-w500-e3000']['common_pixels'],4477)
        self.assertTrue(all((ROOT/'data/remote23/extra'/s['fcover_preview']).is_file() for s in index['observations']))
        with tempfile.TemporaryDirectory() as state:
            snapshot = App(state=state).snapshot()
        recent = [s['date'] for s in snapshot['scenes'] if s['date'].startswith('2026')]
        self.assertEqual((len(recent),set(recent)),(85,days))
        self.assertEqual(snapshot['latest_scene'],max(days))
        self.assertTrue(all(r['latest']['date']<'2026-12' for r in snapshot['assessments']))
        for row in snapshot['assessments']:
            self.assertGreater(row['latest']['date'],'2026-08-20')

    def test_download_links_and_period_switch(self):
        from server import App, Handler, ThreadingHTTPServer
        import threading
        from urllib.request import build_opener, ProxyHandler
        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv:
            srv.app=App(state=Path(tmp)/'state')
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            root='http://127.0.0.1:'+str(srv.server_port)+'/api/pro/'
            opener=build_opener(ProxyHandler({}))
            def get(url,mime='application/json'):
                with opener.open(root+url,timeout=60) as res:
                    self.assertEqual(res.headers.get_content_type(),mime)
                    return res.read()
            try:
                home = json.loads(get('report/summary?zone_id=south-w500-e3000'))
                self.assertEqual((home['before'],home['after']),(['2025-10-19'],['2026-10-19']))
                self.assertEqual(home['inspection_period']['after_date'],home['after'][0])
                self.assertEqual(home['optical']['methods']['snap']['common_pixels'],4477)
                offline=get('report/document?zone_id=south-w500-e3000','text/html').decode()
                self.assertEqual(home['coverage']['annual_counts'],read(BASE/'assessment.json')['annual_counts'])
                self.assertIn('68 / 68 / 49',offline)
                self.assertEqual(offline.count('data:image/png;base64,'),2)
                summer=json.loads(get('report/summary?zone_id=south-w500-e3000&period=opt-summer_census_2026'))
                self.assertEqual(set(summer['seasonal']['years']),{'2025','2026'})
                self.assertIsNone(summer['inspection_period'])
                query='?zone_id=south-w500-e3000&period=opt-summer_2021_2025'
                preview=json.loads(get('report/preview'+query))
                self.assertEqual(preview['seasonal_check']['common_pixels'],5269)
                query='?zone_id=south-w500-e3000&period=opt-summer_census'
                report=json.loads(get('report/summary'+query))
                html=get('report/document'+query,'text/html').decode()
                self.assertIn('14.56',html)
                self.assertIn('平均植被盖度从 53.68% 升至 68.24%',html)
                self.assertIn('平均植被盖度从 61.98% 升至 69.33%',preview['html'])
                self.assertIn('52.69',html)
                self.assertIn('data:image/svg+xml;base64,',html)
                self.assertIn('年度地类筛查',html)
                self.assertIn('南帮以外的分类表现',html)
                self.assertIn('<details class=\'class-check\'>',html)
                for note in ('核对结果','待核查','评估影响','本版三分类','低植被查全率','查全优先','原特征方案'):
                    self.assertIn(note,preview['html'])
                    self.assertIn(note,html)
                for phrase in ('不能证明','无法估计','不能当作','未纳入','缺乏支持','待人工复核','SHA256','SHA-256','指纹','模型正文','核算结果','区外选模','版本 2.2.1','_MSIL2A_','_T51TWG_','训练标签','本期配对盖度数据为空'):
                    self.assertNotIn(phrase,html)
                self.assertEqual(get('remote/phenology/south.csv','text/csv'),(PRODUCTS/'south_604.csv').read_bytes())
                other=get('report/document?zone_id=west-28-5&period=opt-summer_2021_2025','text/html').decode()
                self.assertNotIn('年度地类筛查',other)
                self.assertEqual(report['optical']['methods']['snap'],preview['seasonal_check'])
                self.assertEqual(len(report['scene_evidence']),len(report['before'])+len(report['after']))
                for filename,mime in [('passes.csv','text/csv'),('passes.json','application/json'),
                                      *((f'summer_{y}.tif','image/tiff') for y in range(2018,2027))]:
                    self.assertEqual(get('remote/'+filename,mime),(BASE/filename).read_bytes())
                for ext,mime in [('csv','text/csv'),('svg','image/svg+xml'),('tif','image/tiff')]:
                    self.assertEqual(get('remote/phenology/transfer.'+ext,mime),
                                     (PRODUCTS/('transfer_2025.'+ext)).read_bytes())
            finally:
                srv.shutdown()

    def test_census_and_provenance(self):
        catalogue = read(BASE/'catalogue.json')
        rows = read(BASE/'passes.json')
        summary = read(BASE/'assessment.json')
        self.assertEqual(len(rows),len({r['id'] for r in rows}))
        self.assertEqual({r['id'] for r in rows},{r['id'] for r in catalogue['passes']})
        for name,stats in summary['sources'].items():
            subset = [r for r in rows if r['source']==name]
            self.assertEqual(stats['passes'],len(subset))
            self.assertEqual(stats['passes'],stats['downloaded']+stats['missing'])
            self.assertEqual(sum(p['matched'] for p in catalogue['queries'] if p['source']==name),stats['products'])
            self.assertEqual(stats['usable'],sum((r['valid'] or 0)>0 for r in subset))
            for row in subset:
                if row['status']=='missing':
                    self.assertTrue(row['reason'])
                    self.assertIsNone(row['valid'])
                else:
                    self.assertTrue(row['bands'])
        self.assertEqual(summary['sources']['s2']['missing'],0)
        for product in summary['products']:
            self.assertEqual(hashlib.sha256((ROOT/product['file']).read_bytes()).hexdigest(), product['sha256'])
        for year,source in summary['years'].items():
            path=BASE/source['file']
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),source['sha256'])
            with rasterio.open(path) as ds:
                count=ds.read(3)
                self.assertTrue(np.array_equal(ds.read_masks(1)>0,count>=2))
        with tempfile.TemporaryDirectory() as state:
            app=SimpleNamespace(root=ROOT,state=Path(state))
            data=handle_get(app,'summary',{'zone_id':'south-w500-e3000'})
            p=next(v for v in data['zones'][0]['comparisons'] if v['id']=='summer_census')
            self.assertEqual(p['methods']['snap'],summary['zones']['south-w500-e3000']['comparison'])

    def test_exact_cohort_and_class_denominators(self):
        audit=read(PRODUCTS/'study.json')['experiment']
        south=audit['scopes']['south-w500-e3000']
        self.assertEqual(south['multi']['matrix'],[[0,0,124],[0,0,0],[0,0,480]])
        self.assertGreater(south['fused']['matrix'][0][0],0)
        self.assertIsNone(south['fused']['classes'][1]['recall'])
        self.assertGreater(south['io_2025']['multi']['classes'][1]['reference_n'],0)
        for method in ('multi','shift','adaptive','grass','prior','fused'):
            stats=south[method]
            self.assertEqual(sum(map(sum,stats['matrix']))+sum(stats['abstained']),604)
        with rasterio.open(PRODUCTS/'transfer_2025.tif') as ds:
            mask=ds.read(ds.descriptions.index('south')+1)
            self.assertEqual(hashlib.sha256(mask.tobytes()).hexdigest(),south['mask_sha256'])
        with (PRODUCTS/'transfer_2025.csv').open(encoding='utf-8-sig') as stream:
            rows=[row for row in csv.DictReader(stream) if row['south']=='1']
        self.assertEqual(len(rows),604)
        self.assertEqual(len({(r['row'],r['col']) for r in rows}),604)
        self.assertEqual(sum(r['reference']=='1' and r['fused']=='1' for r in rows),south['fused']['matrix'][0][0])


class Narratives(TestCase):
    def test_compatible_api_transport(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading
        captured={}
        class Fixture(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                captured.update(path=self.path,header=self.headers.get('Authorization'),
                                body=json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'choices':[{'message':{'content':'均值上升，但局部增减并存。建议优先核查减少区，复测地面盖度。'}}]}).encode())
        with HTTPServer(('127.0.0.1',0),Fixture) as srv:
            threading.Thread(target=srv.handle_request,daemon=True).start()
            pack=narrative.facts(self.report)
            value=narrative.infer(f'http://127.0.0.1:{srv.server_port}/v1','transport-test','fake-test-value',pack)
            self.assertEqual(value,narrative.validate(value,pack))
        self.assertEqual(captured['path'],'/v1/chat/completions')
        self.assertEqual(captured['header'],'Bearer fake-test-value')
        self.assertNotIn('敏感',str(captured['body']))
        self.assertNotIn('grammar',captured['body'])

    def setUp(self):
        self.report={'settings':dict(zone_id='south',unit_id=None,period='summer'),
                'mode':'work','scope':{'geometry':{},'name':'敏感名称'},'before':['2021-07-17'],'after':['2025-07-11'],
                'scene_evidence':[],'thresholds':{},'inspection_period':None,'unit_inspection':None,
                'field_observations':[{'notes':'敏感备注'}],'checks':[],
                'optical':{'methods':{'snap':dict(delta={'mean':3.5},common_ha=3,loss_ha=1,gain_ha=2)}}}

    def test_guard(self):
        pack=narrative.facts(self.report)
        self.assertNotIn('敏感',str(pack))
        for text in ('均值上升，局部增减并存。建议优先核查减少区，结果以现场调查为准。',
                     '均值上升，项目组提供。建议优先核查减少区。',
                     '均值上升，本结果仅供参考。建议现场复核。','均值下降，缺测地段仍需补查。建议现场复核。','均值上升，变化达99%。建议优先核查缺测地段。',
                     '均值上升，工程已验收。建议优先核查减少区。','<b>均值上升</b>'):
            with self.assertRaises(ValueError):
                narrative.validate(text,pack)
        with mock.patch.dict('os.environ',MINEGREEN_LLM_BASE_URL='http://example.org/v1'):
            with self.assertRaises(ValueError):
                narrative.config()

    def test_cache_scope_and_service_failure(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict('os.environ',
                 MINEGREEN_LLM_BASE_URL='http://localhost:8769/v1',MINEGREEN_LLM_MODEL='test'):
            app=SimpleNamespace(root=Path(tmp),state=Path(tmp))
            with mock.patch.object(narrative,'infer',return_value='均值上升，但局部增减并存。建议优先核查减少区，复测地面盖度。'):
                self.assertEqual(narrative.resolve(app,self.report,True)['status'],'ready')
            self.assertEqual(narrative.resolve(app,self.report)['status'],'ready')
            self.report['after']=['2025-08-07']
            self.assertEqual(narrative.resolve(app,self.report)['status'],'idle')
            with mock.patch.object(narrative,'infer',side_effect=TimeoutError()):
                self.assertEqual(narrative.resolve(app,self.report,True)['status'],'failed')
            self.report['optical']=None
            self.assertEqual(narrative.resolve(app,self.report,True)['status'],'unsupported')
