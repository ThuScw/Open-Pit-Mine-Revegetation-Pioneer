import unittest,tempfile,sys,json,threading,urllib.request,urllib.error
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import App,ROOT,geometry,Handler,ThreadingHTTPServer

class WorkflowTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.app=App(state=self.tmp.name)
 def tearDown(self):self.tmp.cleanup()
 def newplot(self):return self.app.save_plot({'name':'测试地块','geometry':self.app.plot('G1')['geometry'],'source':'测试工程边界'})
 def test_observation_time_and_persistence(self):
  a=self.app.snapshot('2023-07-01')
  for x in a['assessments']:self.assertTrue(all(r['date']<='2023-07-01' for r in x['series']))
  p=self.newplot();self.assertEqual(App(state=self.tmp.name).plot(p['id'])['name'],'测试地块')
  self.assertEqual(self.app.assessment(p,'2023-07-01')['status'],'supplement')
 def test_monitoring_export_contains_only_observation_records(self):
  p=self.newplot()
  with self.app.db() as db:
   db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,1)",('old',p['id'],'inspection','assigned','{}'))
   db.execute("INSERT INTO records VALUES(?,?,?,?,?)",('old-event',p['id'],'event','{"date":"2023-07-01"}','2023-07-01'))
  self.app.add_survey({'plot_id':p['id'],'date':'2025-07-01','operator':'检查员','note':'草本覆盖',
                       'conclusion':'normal','evidence':'OBS-01','fvc':.65})
  exported=self.app.snapshot('2025-07-02')
  self.assertNotIn('tasks',exported)
  self.assertEqual([r['evidence'] for r in exported['records']],['OBS-01'])
  self.assertEqual(self.app.snapshot('2023-07-01')['records'],[])
  with self.app.db() as db:self.assertEqual(db.execute("SELECT count(*) FROM tasks WHERE id='old'").fetchone()[0],1)
 def test_monitoring_boundary_rejects_work_management(self):
  p=self.newplot()
  for key in ['owner','stage','start_date','target_fvc']:
   with self.subTest(key=key),self.assertRaises(ValueError):
    self.app.save_plot({'id':p['id'],'version':1,'name':p['name'],'source':p['source'],key:'test'})
 def test_cache_invalidation(self):
  p=self.newplot();path=Path(self.tmp.name)/('observations_'+p['id']+'.json');path.write_text(json.dumps({'boundary_version':1,'observations':[{'date':'2024-07-01','ndvi':.5,'land_valid_fraction':1}]}))
  self.assertEqual(len(self.app.observations(p)),1)
  edit={k:p[k] for k in ('id','version','source','name')};q=self.app.save_plot({**edit,'name':'更新地块'})
  self.assertEqual(self.app.observations(q),[])
  with self.assertRaises(RuntimeError):self.app.save_plot(edit)
  with self.assertRaises(ValueError):self.app.save_plot(self.app.plot('G1'))
 def test_geometry_and_measurement_validation(self):
  for coords in [[[[0,0],[1,1],[0,1],[1,0],[0,0]]],[[[0,0],[1,0],[2,0],[0,0]]],[[[0,0],[1,0],[1,1],[1,0],[0,1],[0,0]]]]:
   with self.assertRaises(ValueError):geometry({'type':'Polygon','coordinates':coords})
  with self.assertRaises(ValueError):self.app.add_survey({'plot_id':'G1','date':'2026-11-27','operator':'测试','note':'测试','evidence':'TEST','conclusion':'normal','fvc':1.2})
 def test_job_constructor_preserves_running_state(self):
  with self.app.db() as db:db.execute('INSERT INTO jobs VALUES(?,?,?)',('test','running','{}'))
  self.assertEqual(App(state=self.tmp.name).snapshot()['jobs'][0]['status'],'running')
  self.assertEqual(App(state=self.tmp.name,recover=True).snapshot()['jobs'][0]['status'],'interrupted')
 def test_http_host_token_export(self):
  s=ThreadingHTTPServer(('127.0.0.1',0),Handler);s.app=self.app;threading.Thread(target=s.serve_forever,daemon=True).start()
  base='http://127.0.0.1:'+str(s.server_port);opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
  try:
   with opener.open(base+'/api/export?as_of=2023-07-01') as r:self.assertEqual(json.load(r)['as_of'],'2023-07-01')
   for script in ['app.js?v=221','brief.js','phenology23.js','remote23.js']:
    with opener.open(base+'/'+script) as r:
     self.assertEqual(r.headers.get_content_type(),'text/javascript')
     self.assertEqual(r.headers['X-Content-Type-Options'],'nosniff')
   for headers in [{'Content-Type':'application/json'},{'X-Ecology-Token':self.app.token,'Origin':'https://unrelated.example'}]:
    with self.assertRaises(urllib.error.HTTPError) as e:opener.open(urllib.request.Request(base+'/api/tasks',data=b'{"plot_id":"G1"}',headers=headers))
    self.assertEqual(e.exception.code,403)
   for retired in ['/api/tasks','/api/tasks/old','/api/events','/api/pro/engineering/quantities']:
    with self.assertRaises(urllib.error.HTTPError) as e:
     opener.open(urllib.request.Request(base+retired,data=b'{}',headers={'X-Ecology-Token':self.app.token}))
    self.assertEqual(e.exception.code,404)
  finally:s.shutdown();s.server_close()

 def test_launcher_can_stop_an_idle_local_instance(self):
  s=ThreadingHTTPServer(('127.0.0.1',0),Handler);s.app=self.app;s.stop_key='test-launcher-key'
  worker=threading.Thread(target=s.serve_forever,daemon=True);worker.start()
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
  url=f'http://127.0.0.1:{s.server_port}/api/local/stop'
  def request(key):return urllib.request.Request(url,method='POST',headers={'X-Minegreen-Stop':key})
  try:
   with self.assertRaises(urllib.error.HTTPError) as denied:opener.open(request('other'))
   self.assertEqual(denied.exception.code,403)
   with self.app.db() as db:db.execute("INSERT INTO jobs VALUES('x','running','{}')")
   with self.assertRaises(urllib.error.HTTPError) as busy:opener.open(request(s.stop_key))
   self.assertEqual(busy.exception.code,409)
   with self.app.db() as db:db.execute("UPDATE jobs SET status='succeeded' WHERE id='x'")
   with opener.open(request(s.stop_key)) as response:self.assertTrue(json.load(response)['stopping'])
   worker.join(3);self.assertFalse(worker.is_alive())
  finally:s.shutdown();s.server_close()

if __name__=='__main__':unittest.main(verbosity=2)
