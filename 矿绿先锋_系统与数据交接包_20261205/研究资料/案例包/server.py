"""MineGuard local research workbench. Python standard library, loopback only."""
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse
import argparse, datetime as dt, hashlib, json, mimetypes, os, secrets, sqlite3, subprocess, sys, threading, uuid
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parent

def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def read_json(path, default=None):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError: return default

class Workbench:
    def __init__(self, root=ROOT):
        self.root=Path(root); self.state=self.root/'state'; self.state.mkdir(exist_ok=True)
        self.dbpath=self.state/'workbench.sqlite3'; self.lock=threading.Lock(); self.token=secrets.token_urlsafe(32)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, kind TEXT, status TEXT, created TEXT, finished TEXT, log TEXT, result_dir TEXT, exit_code INTEGER);
            CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY, task_id TEXT, created TEXT, mode TEXT, observation TEXT, evidence TEXT, operator TEXT, source_hash TEXT);
            CREATE TABLE IF NOT EXISTS task_state(task_id TEXT PRIMARY KEY, status TEXT, updated TEXT);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, created TEXT, action TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);''')
            db.execute("UPDATE jobs SET status='interrupted',finished=? WHERE status IN ('queued','running')",(now(),))
        self.audit('server_start',{'pid':os.getpid()})
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.dbpath,timeout=10);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()
    def audit(self, action, detail):
        with self.db() as db: db.execute('INSERT INTO audit(created,action,detail) VALUES(?,?,?)',(now(),action,json.dumps(detail,ensure_ascii=False)))
    def results(self):
        with self.db() as db: row=db.execute("SELECT value FROM settings WHERE key='active_results'").fetchone()
        path=self.root/(row['value'] if row else 'results')
        return path if path.is_dir() else self.root/'results'
    def tasks(self):
        tasks=read_json(self.results()/'tasks.json',[])
        with self.db() as db:
            states={r['task_id']:r['status'] for r in db.execute('SELECT * FROM task_state')}
            feedback=[dict(r) for r in db.execute('SELECT * FROM feedback ORDER BY created DESC')]
        for task in tasks:
            task['workflow_status']=states.get(task['task_id'],'candidate')
            task['feedback']=[f for f in feedback if f['task_id']==task['task_id']]
        return tasks
    def mutate_task(self,task_id,payload):
        task=next((t for t in self.tasks() if t['task_id']==task_id),None)
        if task is None: raise ValueError('任务不存在于当前实验版本')
        action=payload.get('action')
        with self.db() as db:
            if action=='plan':
                if task['workflow_status']!='candidate':raise ValueError('仅候选任务可加入核查计划')
                status='planned'
            elif action=='feedback':
                mode=payload.get('mode','demo');obs=payload.get('observation','');evidence=payload.get('evidence','');operator=payload.get('operator','')
                if mode not in ['demo','field_record']:raise ValueError('记录类型必须为 demo 或 field_record')
                if not isinstance(obs,str) or not 5<=len(obs)<=2000:raise ValueError('观察记录须为 5–2000 字')
                if not isinstance(evidence,str) or len(evidence)>1000:raise ValueError('证据引用过长')
                if not isinstance(operator,str) or len(operator)>80:raise ValueError('记录人字段无效')
                if mode=='field_record' and (not evidence.strip() or not operator.strip()):raise ValueError('现场记录需填写记录人及证据引用；提交后仍待专业核验')
                task_hash=hashlib.sha256((self.results()/'tasks.json').read_bytes()).hexdigest()
                db.execute('INSERT INTO feedback VALUES(?,?,?,?,?,?,?,?)',(uuid.uuid4().hex,task_id,now(),mode,obs,evidence,operator,task_hash))
                status='demo_recorded' if mode=='demo' else 'field_record_pending_review'
            else:raise ValueError('不支持的任务操作')
            db.execute('INSERT INTO task_state VALUES(?,?,?) ON CONFLICT(task_id) DO UPDATE SET status=excluded.status,updated=excluded.updated',(task_id,status,now()))
            db.execute('INSERT INTO audit(created,action,detail) VALUES(?,?,?)',(now(),'task_'+action,json.dumps({'task_id':task_id,'status':status},ensure_ascii=False)))
        return {'task_id':task_id,'status':status}
    def jobs(self):
        with self.db() as db:rows=[dict(r) for r in db.execute('SELECT * FROM jobs ORDER BY created DESC LIMIT 25')]
        for row in rows:
            path=self.root/row['log'];row['tail']=path.read_text(encoding='utf-8',errors='replace')[-6000:] if path.exists() else ''
        return rows
    def model_suite(self):
        with self.db() as db: row=db.execute("SELECT value FROM settings WHERE key='active_suite'").fetchone()
        path=self.root/row['value'] if row else self.results()/'model_suite'
        suite=read_json(path/'model_suite.json',{})
        taskfile=self.results()/'tasks.json'
        if suite and taskfile.exists() and suite.get('base_tasks_sha256')!=hashlib.sha256(taskfile.read_bytes()).hexdigest():return {}
        return suite
    def start_job(self,kind):
        if kind not in ['verify','analyze','models']:raise ValueError('作业类型无效')
        if kind=='analyze':
            selected=read_json(self.root/'data/raw/selected_items.json',[])
            missing=[x['id'] for x in selected if not (self.root/'data/raw/crops'/(x['id']+'.json')).exists()]
            if missing:raise ValueError(f'冻结清单还有 {len(missing)} 景未完成下载，请先补齐数据')
        with self.lock:
            with self.db() as db:
                if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():raise RuntimeError('已有作业运行中，请等待完成')
                jid=dt.datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]
                log=f'state/job_{jid}.log';out=f'runs/{jid}'
                db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',(jid,kind,'queued',now(),None,log,out,None))
            threading.Thread(target=self._run,args=(jid,kind,log,out),daemon=True).start()
        self.audit('job_start',{'job_id':jid,'kind':kind});return {'job_id':jid}
    def _run(self,jid,kind,log,out):
        with self.db() as db:db.execute("UPDATE jobs SET status='running' WHERE id=?",(jid,))
        code=-1
        try:
            env=os.environ.copy();env['MINEGUARD_RESULTS']=str(self.root/out);env['MINEGUARD_VERIFY_RESULTS']=str(self.results());env['MINEGUARD_BASE_RESULTS']=str(self.results());env['PYTHONUTF8']='1'
            script={'verify':'verify_case.py','analyze':'analyze.py','models':'run_model_suite.py'}[kind]
            with (self.root/log).open('w',encoding='utf-8') as f:
                process=subprocess.run([sys.executable,'-X','utf8',str(self.root/script)],cwd=self.root,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=3600,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            code=process.returncode
            if code==0 and kind=='analyze':
                summary=read_json(self.root/out/'summary.json');tasks=read_json(self.root/out/'tasks.json')
                if not summary or not tasks:raise ValueError('结果不完整，保留上一版本')
                with self.db() as db:db.execute("INSERT INTO settings VALUES('active_results',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(out,))
            if code==0 and kind=='models':
                suite=read_json(self.root/out/'model_suite.json',{})
                if len(suite.get('engines',[]))!=5 or any(e['status']!='ready' for e in suite['engines']):raise ValueError('模型运行结果不完整')
                with self.db() as db:db.execute("INSERT INTO settings VALUES('active_suite',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(out,))
        except Exception as exc:
            code=-1
            with (self.root/log).open('a',encoding='utf-8') as f:f.write('\nJOB ERROR: '+str(exc))
        with self.db() as db:db.execute('UPDATE jobs SET status=?,finished=?,exit_code=? WHERE id=?',('succeeded' if code==0 else 'failed',now(),code,jid))
        self.audit('job_finish',{'job_id':jid,'exit_code':code})
    def snapshot(self):
        crops=list((self.root/'data/raw/crops').glob('*.tif'));selected=read_json(self.root/'data/raw/selected_items.json',[])
        if isinstance(selected,dict):selected=selected.get('features',selected.get('items',[]))
        return {'app':'矿安哨兵运行中心','version':'0.2.0','results':str(self.results().relative_to(self.root)),
                'summary':read_json(self.results()/'summary.json'), 'downloaded_scenes':len(crops),'selected_scenes':len(selected),
                'forecast':read_json(self.results()/'forecast.json'),'model_run':read_json(self.results()/'model_run.json'),
                'metrics':read_json(self.results()/'metrics.json',[]),'release_status':read_json(self.results()/'release_status.json',[]),'tasks':self.tasks(),'jobs':self.jobs(),
                'model_suite':self.model_suite()}

class Handler(BaseHTTPRequestHandler):
    server_version='MineGuard/0.1'
    def send(self,data,status=200,ctype='application/json; charset=utf-8'):
        raw=json.dumps(data,ensure_ascii=False,allow_nan=False).encode() if not isinstance(data,bytes) else data
        self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.end_headers();self.wfile.write(raw)
    def allowed_host(self):
        return self.headers.get('Host','') in [f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}']
    def do_GET(self):
        if not self.allowed_host():return self.send({'error':'只接受本机访问'},403)
        app=self.server.app;path=urlparse(self.path).path
        if path=='/api/session':return self.send({'token':app.token})
        if path=='/api/snapshot':return self.send(app.snapshot())
        if path=='/api/models':return self.send(app.model_suite())
        if path=='/api/datasets':return self.send(read_json(app.results()/'scene_inventory.json',[]))
        if path=='/api/cells':return self.send(read_json(app.results()/'cell_metrics.json',[]))
        if path=='/api/observability':return self.send(read_json(app.results()/'observability_metrics.json',[]))
        if path=='/api/feedback':
            with app.db() as db:data=[dict(r) for r in db.execute('SELECT * FROM feedback ORDER BY created')]
            return self.send(data)
        if path=='/api/audit':
            with app.db() as db:data=[dict(r) for r in db.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 100')]
            return self.send(data)
        if path=='/api/map':return self.send(read_json(app.results()/'map_geometry.json',{}))
        if path.startswith('/results/'):
            base=app.results();relative=path[len('/results/'):]
        else:base=app.root/'web';relative=path.lstrip('/') or 'index.html'
        target=(base/relative).resolve()
        if not target.is_relative_to(base.resolve()) or not target.is_file():return self.send({'error':'文件不存在'},404)
        return self.send(target.read_bytes(),ctype=mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
    def do_POST(self):
        if not self.allowed_host():return self.send({'error':'只接受本机访问'},403)
        origin=self.headers.get('Origin');allowed=[f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}']
        if (origin and origin not in allowed) or self.headers.get('X-MineGuard-Token')!=self.server.app.token:return self.send({'error':'请求来源或会话凭证无效'},403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=16384:raise ValueError('请求体须为 1–16384 字节')
            payload=json.loads(self.rfile.read(n));path=urlparse(self.path).path
            if not isinstance(payload,dict):raise ValueError('请求体须为 JSON 对象')
            if path=='/api/jobs':return self.send(self.server.app.start_job(payload.get('kind')),202)
            if path.startswith('/api/tasks/'):
                return self.send(self.server.app.mutate_task(path.rsplit('/',1)[-1],payload))
            return self.send({'error':'接口不存在'},404)
        except (ValueError,TypeError,KeyError) as exc:return self.send({'error':str(exc)},400)
        except RuntimeError as exc:return self.send({'error':str(exc)},409)
    def log_message(self,fmt,*args):pass

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8765);args=parser.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.app=Workbench()
    print(f'MineGuard ready: http://127.0.0.1:{server.server_port}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=='__main__':main()
