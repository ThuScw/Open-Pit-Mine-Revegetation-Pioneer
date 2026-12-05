"""Meaningful integration checks for local writes, job isolation and evidence labels."""
import tempfile, unittest, json, threading, time, urllib.request, urllib.error, hashlib
from pathlib import Path
from server import Workbench, Handler, ThreadingHTTPServer

class SystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        (self.root/'results').mkdir();(self.root/'web').mkdir()
        (self.root/'results/tasks.json').write_text(json.dumps([{'task_id':'T1','cell_id':'G1'}]),encoding='utf-8')
        (self.root/'web/index.html').write_text('ok',encoding='utf-8')
        self.app=Workbench(self.root)
    def tearDown(self):self.tmp.cleanup()
    def test_demo_and_field_evidence_are_distinct(self):
        self.app.mutate_task('T1',{'action':'feedback','observation':'演示流程核查记录','mode':'demo'})
        task=self.app.tasks()[0]
        self.assertEqual(task['workflow_status'],'demo_recorded');self.assertEqual(task['feedback'][0]['mode'],'demo')
        with self.assertRaises(ValueError):self.app.mutate_task('T1',{'action':'feedback','observation':'现场尚未验证记录','mode':'field_record'})
        self.app.mutate_task('T1',{'action':'feedback','observation':'现场待核验记录内容','mode':'field_record','operator':'测试员','evidence':'fixture-photo-001'})
        self.assertEqual(self.app.tasks()[0]['workflow_status'],'field_record_pending_review')
        self.assertEqual(len(self.app.tasks()[0]['feedback']),2)
    def test_only_existing_tasks_can_change(self):
        with self.assertRaises(ValueError):self.app.mutate_task('MISSING',{'action':'plan'})
        self.app.mutate_task('T1',{'action':'plan'})
        with self.assertRaises(ValueError):self.app.mutate_task('T1',{'action':'plan'})
    def test_feedback_is_persistent_and_hash_linked(self):
        self.app.mutate_task('T1',{'action':'feedback','observation':'仅测试追加保存机制','mode':'demo'})
        reopened=Workbench(self.root);f=reopened.tasks()[0]['feedback'][0]
        self.assertEqual(len(f['source_hash']),64);self.assertEqual(f['observation'],'仅测试追加保存机制')
    def test_job_allowlist_and_failed_run_preserve_results(self):
        with self.assertRaises(ValueError):self.app.start_job('../../anything')
        (self.root/'analyze.py').write_text('import time\ntime.sleep(.5)\nraise SystemExit(2)\n')
        self.app.start_job('analyze')
        with self.assertRaises(RuntimeError):self.app.start_job('analyze')
        for _ in range(100):
            if self.app.jobs()[0]['status']=='failed':break
            time.sleep(.05)
        self.assertEqual(self.app.jobs()[0]['status'],'failed');self.assertEqual(self.app.results(),self.root/'results')
    def test_complete_job_activates_new_version(self):
        (self.root/'analyze.py').write_text("import os,json\nfrom pathlib import Path\np=Path(os.environ['MINEGUARD_RESULTS']);p.mkdir(parents=True)\n(p/'summary.json').write_text('{\"test\":true}')\n(p/'tasks.json').write_text('[{\"task_id\":\"T2\"}]')\n")
        job=self.app.start_job('analyze')
        for _ in range(100):
            if self.app.jobs()[0]['status']=='succeeded':break
            time.sleep(.05)
        self.assertEqual(self.app.jobs()[0]['status'],'succeeded');self.assertEqual(self.app.results().name,job['job_id'])
    def test_http_write_requires_token_and_local_origin(self):
        srv=ThreadingHTTPServer(('127.0.0.1',0),Handler);srv.app=self.app
        th=threading.Thread(target=srv.serve_forever,daemon=True);th.start()
        base=f'http://127.0.0.1:{srv.server_port}'
        try:
            payload=json.dumps({'action':'plan'}).encode()
            for headers in [{},{'X-MineGuard-Token':self.app.token,'Origin':'https://example.com'}]:
                req=urllib.request.Request(base+'/api/tasks/T1',data=payload,headers=headers)
                with self.assertRaises(urllib.error.HTTPError) as ctx:urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code,403)
            req=urllib.request.Request(base+'/api/tasks/T1',data=payload,headers={'X-MineGuard-Token':self.app.token,'Origin':base})
            with urllib.request.urlopen(req) as r:self.assertEqual(json.load(r)['status'],'planned')
            with self.assertRaises(urllib.error.HTTPError):urllib.request.urlopen(base+'/results/../../server.py')
        finally:srv.shutdown();srv.server_close();th.join()
    def test_suite_never_attaches_to_different_input_release(self):
        target=self.root/'results/model_suite';target.mkdir()
        p=target/'model_suite.json'
        p.write_text(json.dumps({'engines':[{'id':'kalman'}],'base_tasks_sha256':'wrong'}))
        self.assertEqual(self.app.model_suite(),{})
        digest=hashlib.sha256((self.root/'results/tasks.json').read_bytes()).hexdigest()
        p.write_text(json.dumps({'engines':[{'id':'kalman'}],'base_tasks_sha256':digest}))
        self.assertEqual(self.app.model_suite()['engines'][0]['id'],'kalman')

if __name__=='__main__':unittest.main(verbosity=2)
