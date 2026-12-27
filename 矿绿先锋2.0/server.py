"""矿绿先锋 · 矿坑复绿观测、地块评估与空间复核。"""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse,parse_qs,unquote
from contextlib import contextmanager
from green_workbench import GreenWorkbench, BEIJING, parse_acquisition
from green_geometry import validate_exclusions
from version import VERSION
from assessment_report import route_professional, ReportDocument, RouteNotFound
import argparse,csv,datetime as dt,hashlib,json,math,mimetypes,secrets,sqlite3,statistics,threading,uuid,sys,subprocess,os

ROOT=Path(__file__).resolve().parent
def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def uid():return uuid.uuid4().hex[:16]
def read(p,default=None):return json.loads(p.read_text(encoding='utf-8')) if p.exists() else default
def date(v):
 if not isinstance(v,str):raise ValueError('请填写日期')
 return dt.date.fromisoformat(v).isoformat()
def text(v,limit=2000,required=False):
 if not isinstance(v,str) or len(v)>limit or (required and not v.strip()):raise ValueError('请检查文本内容及长度')
 return v.strip()
def number(v,lo,hi):
 if v in [None,'']:return None
 if isinstance(v,bool):raise ValueError('数值格式无效')
 x=float(v)
 if not math.isfinite(x) or not lo<=x<=hi:raise ValueError(f'数值须在 {lo} 至 {hi} 之间')
 return x
def geometry(g):
 if not isinstance(g,dict) or g.get('type')!='Polygon':raise ValueError('边界须为GeoJSON Polygon')
 rings=g.get('coordinates',[])
 if len(rings)!=1:raise ValueError('请导入单外环地块边界')
 ring=rings[0]
 if not 4<=len(ring)<=500 or ring[0]!=ring[-1]:raise ValueError('地块边界需闭合并包含3—499个顶点')
 for p in ring:
  if not isinstance(p,list) or len(p)!=2:raise ValueError('坐标使用经度、纬度两个数值')
  number(p[0],-180,180);number(p[1],-85,85)
  if None in p or any(not isinstance(a,(int,float)) or isinstance(a,bool) for a in p):raise ValueError('坐标须为数字')
 area=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(ring,ring[1:])))
 if area<1e-10:raise ValueError('边界面积为零')
 def orient(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
 def on(a,b,c):return abs(orient(a,b,c))<1e-12 and min(a[0],b[0])<=c[0]<=max(a[0],b[0]) and min(a[1],b[1])<=c[1]<=max(a[1],b[1])
 if len({tuple(p) for p in ring[:-1]})!=len(ring)-1:raise ValueError('地块边界存在重复顶点')
 for i in range(len(ring)-1):
  for j in range(i+2,len(ring)-1):
   if i==0 and j==len(ring)-2:continue
   a,b,c,d=ring[i],ring[i+1],ring[j],ring[j+1]
   if (orient(a,b,c)*orient(a,b,d)<0 and orient(c,d,a)*orient(c,d,b)<0) or on(a,b,c) or on(a,b,d) or on(c,d,a) or on(c,d,b):raise ValueError('地块边界存在自相交')
 return g

class App:
 def __init__(self,root=ROOT,state=None,recover=False):
  self.root=Path(root);self.state=Path(state) if state else self.root/'state';self.state.mkdir(parents=True,exist_ok=True)
  self.dbpath=self.state/'ecology.sqlite3';self.token=secrets.token_urlsafe(32);self.run_lock=threading.Lock()
  with self.db() as db:
   db.executescript('''CREATE TABLE IF NOT EXISTS plots(id TEXT PRIMARY KEY,body TEXT NOT NULL,version INTEGER NOT NULL);
   CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,plot_id TEXT NOT NULL,kind TEXT NOT NULL,body TEXT NOT NULL,created TEXT NOT NULL);
   CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,plot_id TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,body TEXT NOT NULL,version INTEGER NOT NULL);
   CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,created TEXT NOT NULL,action TEXT NOT NULL,body TEXT NOT NULL);
   CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,status TEXT NOT NULL,body TEXT NOT NULL);''')
   if not db.execute('SELECT 1 FROM plots').fetchone():
    for f in read(self.root/'data/research_cells.geojson',{})['features']:
     p=f['properties'];body={'id':p['cell_id'],'name':p['name'].replace('研究网格','观测区'),'kind':'reference','geometry':f['geometry'],'stage':'unknown','vegetation':'待登记','start_date':None,'target_fvc':None,'owner':'','source':'历史遥感观测区','created':now()}
     db.execute('INSERT INTO plots VALUES(?,?,1)',(body['id'],json.dumps(body,ensure_ascii=False)))
   if recover:db.execute("UPDATE jobs SET status='interrupted' WHERE status='running'")
  self.scenes=read(self.root/'data/scene_inventory.json',[]);self.models=read(self.root/'data/model_suite.json',{})
  self.obs=[]
  with (self.root/'data/observations.csv').open(encoding='utf-8-sig') as f:
   for r in csv.DictReader(f):
    self.obs.append({**r,**{k:float(r[k]) if r[k] else None for k in ['ndvi','valid_fraction','land_valid_fraction','water_ha']},'processing_version':'archive-ndwi-v1','quality_threshold':.85,'water_method':'NDWI>0.15; NDVI<0.2; valid_fraction>=0.95'})
  # Mine-wide reference names stay separate from plot and survey evidence.
  self.mine_vegetation=read(self.root/'data/mine_vegetation.json',{})
  dataset=read(self.root/'data/coverage/scene_index.json',{})
  self.census=None
  if dataset:
   coverage=read(self.root/'data/coverage/assessment.json',{})
   if dataset['ledger_sha256']!=coverage['ledger_sha256']:raise ValueError('请同步更新过境清单和年度评估')
   self.census={k:coverage[k] for k in ('start','end','annual_counts','sources','ledger_sha256')}
   self.scenes=dataset['scenes']
  latest_rows=read(self.root/'data/recent_observations.json',[])
  years={row['date'][:4] for row in latest_rows}
  self.obs=[row for row in self.obs if row['date'][:4] not in years]
  self.obs.extend({**row,'quality_threshold':.85} for row in latest_rows)
  self.latest=max(r['date'] for r in self.obs)
  self.green=GreenWorkbench(self)
 @contextmanager
 def db(self):
  conn=sqlite3.connect(self.dbpath,timeout=20);conn.row_factory=sqlite3.Row
  try:
   with conn:yield conn
  finally:conn.close()
 def audit(self,db,action,body):db.execute('INSERT INTO audit(created,action,body) VALUES(?,?,?)',(now(),action,json.dumps(body,ensure_ascii=False)))
 def plots(self):
  with self.db() as db:return [{**json.loads(r['body']),'version':r['version']} for r in db.execute('SELECT * FROM plots ORDER BY id')]
 def plot(self,id):
  p=next((p for p in self.plots() if p['id']==id),None)
  if p is None:raise ValueError('请选择有效地块')
  return p
 def records(self,kind=None):
  with self.db() as db:
   rows=db.execute('SELECT * FROM records ORDER BY created DESC')
   return [{**json.loads(r['body']),'id':r['id'],'plot_id':r['plot_id'],'kind':r['kind'],'created':r['created']} for r in rows if kind is None or r['kind']==kind]
 def monitoring_plot(self,plot):
  fields=('id','name','geometry','kind','version','vegetation','source','exclusions','target_fvc','vegetation_stage','established_on')
  return {key:plot[key] for key in fields if key in plot}
 def observations(self,p):
  if p['kind']=='reference':return [r for r in self.obs if r['cell_id']==p['id']]
  cached=read(self.state/('observations_'+p['id']+'.json'),{})
  return cached.get('observations',[]) if cached.get('boundary_version')==p['version'] else []
 def assessment(self,p,asof):
  quality=.85 if p['kind']=='reference' else .8
  rows=[r for r in self.observations(p) if r['date']<=asof];good=sorted([r for r in rows if r.get('ndvi') is not None and r.get('land_valid_fraction',0)>=quality],key=lambda r:r['date'])
  latest=good[-1] if good else None;baseline=None;delta=None;refs=[]
  surveys=[r for r in self.records('survey') if r['plot_id']==p['id'] and r['date']<=asof]
  status='supplement';reason='补充有效影像，建立地块观测序列';age=None
  if latest:
   target=dt.date.fromisoformat(latest['date']);age=(dt.date.fromisoformat(asof)-target).days
   def season_distance(r):
    doy=dt.date.fromisoformat(r['date']).timetuple().tm_yday;d=abs(doy-target.timetuple().tm_yday);return min(d,366-d)
   refs=[r['ndvi'] for r in good if r['date'][:4]<latest['date'][:4] and season_distance(r)<=30]
   baseline=statistics.median(refs) if len(refs)>=3 else None
   delta=latest['ndvi']-baseline if baseline is not None else None
   status='tracking';reason='沿生长阶段持续跟踪植被变化'
   if age>45:status='supplement';reason=f'最近有效观测距评价日 {age} 天。请检索近期低云量影像。'
   elif p.get('start_date') and latest['date']<p['start_date']:reason='这期影像记录了修复前的地表状况。'
   elif target.month not in range(5,10):status='seasonal';reason='当前处于生长季外，建议对照历年同月的植被情况。'
   elif delta is not None and delta<-.1:status='check';reason='植被指数低于历史同期，请复查地表扰动和植被覆盖。'
   elif baseline is None:reason='请补充往年同季影像，建立对照。'
  return {'plot_id':p['id'],'name':p['name'],'as_of':asof,'status':status,'reason':reason,'latest':latest,'baseline':baseline,'baseline_n':len(refs),'delta':delta,'age_days':age,'valid_count':len(good),'total_count':len(rows),'series':good,'surveys':surveys,'algorithm':'seasonal-median-v1','threshold':-.1,'quality_threshold':quality,'boundary_version':p['version'],'run_id':hashlib.sha256(json.dumps([p['id'],p['version'],asof,latest,baseline],sort_keys=True).encode()).hexdigest()[:12]}
 def snapshot(self,asof=None):
  all_scenes=self.green.inventory()
  imported=[{'scene_id':s['scene_id'],'date':parse_acquisition(s['acquired_at']).astimezone(BEIJING).date().isoformat(),'acquired_at':s['acquired_at'],
             'valid_fraction':None,'source':'','collection':s['collection']}
            for s,_ in all_scenes if s['kind']=='imported']
  # The same product may have been cropped more than once for different plot extents.
  included={s.get('item_id') for s in self.scenes}
  imported=list({s['scene_id'].split('--')[0]:s for s in imported if s['scene_id'].split('--')[0] not in included}.values())
  latest=max([self.latest]+[s['date'] for s in imported])
  asof=date(asof or latest);plots=self.plots();assess=[self.assessment(p,asof) for p in plots]
  with self.db() as db:
   jobs=[{**json.loads(r['body']),'id':r['id'],'status':r['status']} for r in db.execute('SELECT * FROM jobs ORDER BY rowid DESC LIMIT 8')]
  return {'app':'矿绿先锋','instance_id':hashlib.sha256(str(self.state.resolve()).encode('utf-8')).hexdigest()[:20],'version':VERSION,'mode':'demo' if self.state.name in ['state_demo','state_presentation'] else 'work','as_of':asof,'latest_scene':latest,'mine_vegetation':self.mine_vegetation,'plots':[self.monitoring_plot(p) for p in plots],'assessments':assess,'records':[r for a in assess for r in a['surveys']],'census':self.census,'scenes':self.scenes if self.census else sorted(self.scenes+imported,key=lambda s:s['date']),'additional_scenes':imported if self.census else [],'models':self.models,'metrics':read(self.root/'data/metrics.json',[]),'jobs':jobs}
 def save_plot(self,v):
  id=v.get('id');old=self.plot(id) if id else None
  if old and old['kind']=='reference':raise ValueError('历史观测区边界已归档，请新建监测地块')
  if set(v)-{'id','version','name','geometry','vegetation','source','exclusions','vegetation_stage','established_on'}:
   raise ValueError('监测地块仅接收名称、空间边界、植被类型和来源')
  body={**(old or {}),'id':id or 'P-'+uid()[:8],'name':text(v.get('name',''),80,True),
        'kind':old['kind'] if old else 'restoration','geometry':geometry(v.get('geometry') or (old or {}).get('geometry')),
        'vegetation':text(v.get('vegetation',(old or {}).get('vegetation','待登记')),80),
        'source':text(v.get('source',''),300,True),'created':(old or {}).get('created',now()),'updated':now()}
  if 'vegetation_stage' in v:
   if v['vegetation_stage'] not in ['unknown','establishing','established']:raise ValueError('请选择植被建植状态')
   body['vegetation_stage']=v['vegetation_stage']
  if 'established_on' in v:
   body['established_on']=date(v['established_on']) if v['established_on'] else None
  exclusions=v.get('exclusions',(old or {}).get('exclusions',[]))
  if not isinstance(exclusions,list) or len(exclusions)>100:raise ValueError('排除区应为不超过 100 个多边形的列表')
  body['exclusions']=[geometry(item) for item in exclusions]
  validate_exclusions(body['geometry'],body['exclusions'])
  with self.db() as db:
   if old:
    if v.get('version')!=old['version']:raise RuntimeError('档案已更新，请刷新后编辑')
    # Metadata and boundary changes form one auditable archive version.
    version=old['version']+1
    r=db.execute('UPDATE plots SET body=?,version=? WHERE id=? AND version=?',(json.dumps(body,ensure_ascii=False),version,id,old['version']))
    if r.rowcount!=1:raise RuntimeError('档案已更新，请刷新后编辑')
   else:version=1;db.execute('INSERT INTO plots VALUES(?,?,?)',(body['id'],json.dumps(body,ensure_ascii=False),version))
   self.audit(db,'plot_saved',{'before':old,'after':body,'version':version})
  return self.monitoring_plot({**body,'version':version})
 def add_survey(self,v):
  p=self.plot(v.get('plot_id'))
  body={'date':date(v.get('date')),'operator':text(v.get('operator',''),80,True),
        'note':text(v.get('note',''),3000,True),'evidence':text(v.get('evidence',''),1000,True),
        'boundary_version':p['version'],'fvc':number(v.get('fvc'),0,1),'conclusion':v.get('conclusion')}
  if body['conclusion'] not in ['normal','issue','review']:raise ValueError('请选择现场结论')
  id=uid()
  with self.db() as db:
   db.execute('INSERT INTO records VALUES(?,?,?,?,?)',(id,p['id'],'survey',json.dumps(body,ensure_ascii=False),now()))
   self.audit(db,'survey_added',{'id':id,'plot_id':p['id']})
  return {'id':id,**body}
 def analyze(self):
  with self.run_lock:
   with self.db() as db:
    if db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():raise RuntimeError('观测分析正在运行')
    id=uid();b={'created':now(),'label':'地块遥感分析'};db.execute('INSERT INTO jobs VALUES(?,?,?)',(id,'running',json.dumps(b)))
   def worker():
    try:
     proc=subprocess.run([sys.executable,'-X','utf8',str(self.root/'analyze_plots.py'),'--state',str(self.state)],cwd=self.root,capture_output=True,text=True,encoding='utf-8',timeout=600,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
     b['log']=(proc.stdout+'\n'+proc.stderr)[-5000:];status='succeeded' if proc.returncode==0 else 'failed'
    except Exception as e:b['log']=str(e);status='failed'
    b['finished']=now()
    with self.db() as db:db.execute('UPDATE jobs SET status=?,body=? WHERE id=?',(status,json.dumps(b,ensure_ascii=False),id))
   threading.Thread(target=worker,daemon=True).start()
  return {'id':id}

class Handler(BaseHTTPRequestHandler):
 def send(self,data,status=200,ctype='application/json; charset=utf-8'):
  raw=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8')
  self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.end_headers();self.wfile.write(raw)
 def host(self):return self.headers.get('Host') in [f'localhost:{self.server.server_port}',f'127.0.0.1:{self.server.server_port}']
 def do_GET(self):
  if not self.host():return self.send({'error':'地址无效'},403)
  a=self.server.app;url=urlparse(self.path);path=unquote(url.path);q=parse_qs(url.query)
  try:
   if path=='/api/session':return self.send({'token':a.token})
   if path.startswith('/api/pro/'):
    params={key:values[0] for key,values in q.items()}
    result=route_professional(a,'GET',path,params)
    if isinstance(result,ReportDocument):return self.send(result.content,ctype=result.content_type)
    return self.send(result)
   if path.startswith('/api/v21/'):
    directory=a.root/'data'/'xilutian21'
    files={'/api/v21/assessment':'assessment.json','/api/v21/zones':'design_zones.geojson',
           '/api/v21/references':'reference_manifest.json','/api/v21/change':'maps/change_patches.geojson',
           '/api/v21/strata':'maps/spectral_strata_2021.geojson','/api/v21/fcover':'fcover/comparison.json'}
    name=files.get(path)
    if path=='/api/v21/fcover':
     info=read(directory/name)
     extra=read(a.root/'data/remote23/cover_index.json',{})
     info['observations']=sorted(info['observations']+extra.get('observations',[]),key=lambda r:r['acquired_utc'],reverse=True)
     info['time_pairs']=extra.get('time_pairs',[])+info['time_pairs']
     return self.send(info)
    if path.startswith('/api/v21/maps/'):
     filename=path.removeprefix('/api/v21/maps/')
     if filename.endswith('.json') and filename[:-5] and all(c.isascii() and (c.isalnum() or c in '-_') for c in filename[:-5]):
      name='maps/'+filename
    if path.startswith('/api/v21/rasters/'):
     filename=path.removeprefix('/api/v21/rasters/')
     if filename and all(c.isascii() and (c.isalnum() or c in '-_.') for c in filename) and '..' not in filename:
      candidate=directory/'fcover'/'rasters'/filename
      if not candidate.is_file():candidate=a.root/'data/remote23/extra'/filename
      if candidate.is_file() and candidate.suffix in ('.tif','.png'):
       return self.send(candidate.read_bytes(),ctype='image/png' if candidate.suffix=='.png' else 'image/tiff')
    if name is None or not (directory/name).is_file():return self.send({'error':'未找到 2.1 数据产品'},404)
    return self.send((directory/name).read_bytes())
   if path.startswith('/api/v2/'):
    params={key:values[0] for key,values in q.items()}
    if path=='/api/v2/job':return self.send(a.green.job(params.get('id')))
    plot=a.plot(params.get('plot_id'))
    asof=date(params.get('as_of') or max([a.latest]+[parse_acquisition(s['acquired_at']).astimezone(BEIJING).date().isoformat() for s,_ in a.green.inventory()]))
    if path=='/api/v2/observations':return self.send(a.green.observations(plot,asof,int(params.get('hours',6)),params.get('day')))
    if path=='/api/v2/outlook':return self.send(a.green.outlook(plot,asof))
    return self.send({'error':'接口不存在'},404)
   if path=='/api/map':return self.send(read(a.root/'data/map_geometry.json',{}))
   if path in ['/api/snapshot','/api/export']:return self.send(a.snapshot(q.get('as_of',[None])[0]))
   if path=='/api/boundaries':return self.send({'type':'FeatureCollection','features':[{'type':'Feature','geometry':p['geometry'],'properties':{k:v for k,v in a.monitoring_plot(p).items() if k!='geometry'}} for p in a.plots()]})
   base=a.root/'web';p=(base/(path.lstrip('/') or 'index.html')).resolve()
   if not p.is_relative_to(base.resolve()) or not p.is_file():return self.send({'error':'未找到页面'},404)
   # The Windows registry can associate .js with text/plain, which blocks ES modules with nosniff.
   static_types={'.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8',
                 '.css':'text/css; charset=utf-8','.html':'text/html; charset=utf-8','.svg':'image/svg+xml'}
   return self.send(p.read_bytes(),ctype=static_types.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or 'application/octet-stream')
  except RouteNotFound as e:return self.send({'error':str(e)},404)
  except (ValueError,TypeError,KeyError) as e:return self.send({'error':str(e)},400)
  except RuntimeError as e:return self.send({'error':str(e)},409)
  except OSError as e:return self.send({'error':'数据访问失败：'+str(e)},502)
 def do_POST(self):
  if not self.host():return self.send({'error':'地址无效'},403)
  if self.path=='/api/local/stop':
   key=getattr(self.server,'stop_key',None)
   if not key or self.headers.get('Origin') or not secrets.compare_digest(self.headers.get('X-Minegreen-Stop',''),key):
    return self.send({'error':'停止服务需要本地启动器凭据'},403)
   with self.server.app.db() as db:
    if db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():
     return self.send({'error':'影像分析正在进行，请完成后再停止。'},409)
   self.send({'stopping':True})
   self.server.shutdown()
   return
  origin=self.headers.get('Origin');allowed=[f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}']
  if (origin and origin not in allowed) or self.headers.get('X-Ecology-Token')!=self.server.app.token:return self.send({'error':'请刷新会话后重试'},403)
  try:
   size=int(self.headers.get('Content-Length','0'))
   path=urlparse(self.path).path
   limit=16*1024*1024 if path.startswith('/api/pro/') else 500000
   if not 0<size<=limit:raise ValueError(f'提交内容须在 1 至 {limit} 字节之间')
   v=json.loads(self.rfile.read(size));a=self.server.app
   if not isinstance(v,dict):raise ValueError('提交格式无效')
   if path.startswith('/api/pro/'):return self.send(route_professional(a,'POST',path,v))
   if path=='/api/v2/compare':return self.send(a.green.compare(v))
   if path=='/api/v2/discover':return self.send(a.green.discover(v))
   if path=='/api/v2/import':return self.send(a.green.import_job(v),202)
   if path=='/api/plots':return self.send(a.save_plot(v))
   if path=='/api/surveys':return self.send(a.add_survey(v))
   if path=='/api/analyze':return self.send(a.analyze(),202)
   return self.send({'error':'接口不存在'},404)
  except RouteNotFound as e:self.send({'error':str(e)},404)
  except (ValueError,TypeError,KeyError,OverflowError) as e:self.send({'error':str(e)},400)
  except RuntimeError as e:self.send({'error':str(e)},409)
  except OSError as e:self.send({'error':'数据访问失败：'+str(e)},502)
 def log_message(self,*args):pass
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8766);parser.add_argument('--state');args=parser.parse_args()
 server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.app=App(state=args.state,recover=True)
 server.stop_key=os.environ.pop('MINEGREEN_STOP_KEY',None)
 print(f'矿绿先锋 http://127.0.0.1:{args.port}',flush=True)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close()
if __name__=='__main__':main()
