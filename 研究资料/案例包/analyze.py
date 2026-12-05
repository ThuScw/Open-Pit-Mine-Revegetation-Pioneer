"""Reproduce quality-filtered observations and a frozen 30-day hindcast experiment.
Run from any directory. Requires packages in requirements.txt.
"""
from pathlib import Path
import os,sys,json,csv,hashlib,datetime,time,platform,math,importlib.metadata
HERE=Path(__file__).resolve().parent
DEPS=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)/'tmp'/'mineguard_case_deps'
if DEPS.exists():sys.path.insert(0,str(DEPS))
os.environ['HF_HUB_OFFLINE']='1'
import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import transform as project
from rasterio.features import geometry_mask
from scipy.ndimage import binary_dilation
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Polygon
fontfile=Path('C:/Windows/Fonts/msyh.ttc')
if fontfile.exists():font_manager.fontManager.addfont(str(fontfile));plt.rcParams['font.family']=font_manager.FontProperties(fname=str(fontfile)).get_name()
plt.rcParams.update({'axes.spines.top':False,'axes.spines.right':False,'axes.unicode_minus':False,'font.size':9,'figure.dpi':150,'savefig.dpi':300,'pdf.fonttype':42,'ps.fonttype':42,'svg.fonttype':'none'})
RAW=HERE/'data'/'raw'
default_output=HERE/'results'
if (default_output/'summary.json').exists():default_output=HERE/'runs'/('manual_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
OUT=Path(os.environ.get('MINEGUARD_RESULTS',str(default_output)));FIG=OUT/'figures';OUT.mkdir(parents=True,exist_ok=True);FIG.mkdir(exist_ok=True)
def dump(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def clean(v):
 if isinstance(v,dict):return {k:clean(x) for k,x in v.items()}
 if isinstance(v,list):return [clean(x) for x in v]
 if isinstance(v,(np.integer,)):return int(v)
 if isinstance(v,(np.floating,float)):return None if not np.isfinite(v) else float(v)
 if isinstance(v,np.ndarray):return clean(v.tolist())
 return v
def rect(a,b,c,d):return [[a,b],[c,b],[c,d],[a,d],[a,b]]
cells=[]
for row,(south,north) in enumerate([(41.8425,41.85),(41.835,41.8425)]):
 for col,(west,east) in enumerate([(123.85,123.87),(123.87,123.89),(123.89,123.91)]):
  cid=f'G{row*3+col+1}'
  ll=rect(west,south,east,north);x,y=project('EPSG:4326','EPSG:32651',*[list(t) for t in zip(*ll)])
  cells.append({'id':cid,'name':['西北研究网格','中北研究网格','东北研究网格','西南研究网格','中南研究网格','东南研究网格'][row*3+col], 'geometry':{'type':'Polygon','coordinates':[ll]},'utm':list(map(list,zip(x,y))), 'center':[(west+east)/2,(south+north)/2]})
dump(OUT/'research_cells.geojson',{'type':'FeatureCollection','features':[{'type':'Feature','geometry':c['geometry'],'properties':{'cell_id':c['id'],'name':c['name'],'boundary_type':'analyst_defined_research_grid'}} for c in cells]})

def observations():
 records=[];scene_records=[];maps={};template=None
 selected=json.loads((RAW/'selected_items.json').read_text(encoding='utf-8'))
 files=[RAW/'crops'/(item['id']+'.tif') for item in selected]
 missing=[p.name for p in files if not p.exists() or not p.with_suffix('.json').exists()]
 assert not missing,'Selected source crops missing: '+', '.join(missing)
 for file in sorted(files):
  meta=json.loads(file.with_suffix('.json').read_text(encoding='utf-8'))
  assert hashlib.sha256(file.read_bytes()).hexdigest()==meta['crop_sha256'],file
  with rasterio.open(file) as ds:
   raw=ds.read();tr=ds.transform;shape=raw.shape[1:];bounds=ds.bounds
  refl=[]
  for i,source in enumerate(meta['sources'][:3]):
   rb=source['raster_metadata'][0];scale=rb.get('scale',.0001)
   offset=0 if meta.get('boa_offset_applied') is True else rb.get('offset',0)
   refl.append(raw[i].astype(float)*scale+offset)
  red,green,nir=refl;scl=raw[3]
  cloud=np.isin(scl,[0,1,3,8,9,10,11]);cloud=binary_dilation(cloud,iterations=1)
  valid=np.isin(scl,[4,5,6])&~cloud&np.all(raw[:3]>0,axis=0)&((red+nir)>.01)&((green+nir)>.01)
  ndvi_all=np.divide(nir-red,nir+red,out=np.full(shape,np.nan),where=valid)
  ndvi_valid=valid&np.isin(scl,[4,5])
  ndvi=np.where(ndvi_valid,ndvi_all,np.nan)
  ndwi=np.divide(green-nir,green+nir,out=np.full(shape,np.nan),where=valid)
  water=(ndwi>.15)&(ndvi_all<.2)&valid
  masks={c['id']:geometry_mask([{'type':'Polygon','coordinates':[c['utm']]}],out_shape=shape,transform=tr,invert=True) for c in cells}
  for c in cells:
   mask=masks[c['id']];n=int(mask.sum());ok=valid&mask;fraction=float(ok.sum()/n)
   land=ndvi_valid&mask;land_fraction=float(land.sum()/n);usable=land_fraction>=.85
   records.append({'scene_id':meta['item_id'],'date':meta['datetime'][:10],'cell_id':c['id'],'valid_fraction':fraction,'land_valid_fraction':land_fraction,'valid_pixels':int(ok.sum()),'total_pixels':n,'ndvi':float(np.nanmedian(ndvi[land])) if usable else None,'water_ha':float(water[ok].sum()*.04) if fraction>=.95 else None,'water_ha_t010':float(((ndwi>.10)&(ndvi_all<.2)&ok).sum()*.04) if fraction>=.95 else None,'water_ha_t020':float(((ndwi>.20)&(ndvi_all<.2)&ok).sum()*.04) if fraction>=.95 else None,'unobserved_ha':float((n-ok.sum())*.04),'catalog_created':meta.get('catalog_created'),'crop_sha256':meta['crop_sha256']})
  scene_records.append({'scene_id':meta['item_id'],'date':meta['datetime'][:10],'valid_fraction':float(valid.mean()),'source':meta['sources'][0]['href']})
  maps[meta['item_id']]={'ndvi':ndvi,'ndwi':ndwi,'water':water,'valid':valid,'rgb':np.clip(np.stack([nir,red,green],axis=-1)/.4,0,1),'tr':tr,'bounds':list(bounds),'masks':masks}
 df=pd.DataFrame(records).sort_values(['date','cell_id']);df.to_csv(OUT/'observations.csv',index=False,encoding='utf-8-sig')
 dump(OUT/'scene_inventory.json',scene_records)
 assert len(df)>0,'No downloaded crops'
 return df,maps,scene_records

def design(dates,origin):
 dt=pd.DatetimeIndex(dates);t=(dt-pd.Timestamp('2021-01-01')).days.to_numpy()/365.25
 return np.column_stack([np.ones(len(t)),t,np.sin(2*np.pi*t),np.cos(2*np.pi*t),np.sin(4*np.pi*t),np.cos(4*np.pi*t)])
def harmonic(x,y,xnew):
 a=design(x,None);b=design(xnew,None);reg=np.diag([0,.1,.1,.1,.1,.1]);return b@np.linalg.solve(a.T@a+reg,a.T@y)

def model_backtest(df):
 import torch
 from chronos import Chronos2Pipeline
 torch.set_num_threads(4);torch.manual_seed(20261126)
 default_model=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)/'tmp'/'mineguard_models'/'chronos-2'
 model_path=os.environ.get('MINEGUARD_MODEL') or (str(default_model) if default_model.exists() else 'amazon/chronos-2')
 is_local=Path(model_path).is_dir();kwargs={'local_files_only':True} if is_local else {'revision':'29ec3766d36d6f73f0696f85560a422f50e8498c'}
 if not is_local:os.environ.pop('HF_HUB_OFFLINE',None)
 start=time.perf_counter();model=Chronos2Pipeline.from_pretrained(str(model_path),device_map='cpu',**kwargs)
 load_seconds=time.perf_counter()-start
 epoch=pd.Timestamp('2021-01-01');ends=pd.date_range(epoch+pd.Timedelta(days=15),'2025-12-31',freq='15D')
 df=df.copy();df['dt']=pd.to_datetime(df['date']);df['bin']=((df['dt']-epoch).dt.days//15).astype(int)
 series={};scene_bins={}
 for c in cells:
  sub=df[df.cell_id==c['id']]
  vals=np.full(len(ends),np.nan);sd={}
  for k,g in sub.groupby('bin'):
   if k<len(vals):
    vals[k]=g.ndvi.dropna().median() if g.ndvi.notna().any() else np.nan;sd[int(k)]=g[g.ndvi.notna()].scene_id.tolist()
  series[c['id']]=vals;scene_bins[c['id']]=sd
 inputs=[];tasks=[];candidates=0;rejected=0
 for c in cells:
  vals=series[c['id']]
  for i,origin in enumerate(ends):
   if origin.year not in [2024,2025] or origin.month not in [5,6,7,8,9] or i+2>=len(vals):continue
   candidates+=1
   past=vals[:i+1];good=np.isfinite(past)
   sub=df[(df.cell_id==c['id'])&(df.dt<origin)&df.ndvi.notna()]
   age=(origin-sub.dt.max()).days if len(sub) else 9999
   if good.sum()<20 or age>25:rejected+=1;continue
   fill=np.clip(harmonic(ends[:i+1][good],past[good],ends[:i+1]),-1,1)
   fill[good]=past[good]
   baseline=np.clip(harmonic(ends[:i+1][good],past[good],ends[i+1:i+3]),-1,1)
   inputs.append(fill.astype('float32'))
   tasks.append({'cell_id':c['id'],'origin':origin.strftime('%Y-%m-%d'),'i':i,'history_observed_bins':int(good.sum()),'history_total_bins':len(past),'input_fill_fraction':float(1-good.mean()),'latest_age_days':int(age),'latest_ndvi':float(past[np.where(good)[0][-1]]),'harmonic':baseline.tolist(),'truth':clean(vals[i+1:i+3]),'truth_scenes':[scene_bins[c['id']].get(i+1,[]),scene_bins[c['id']].get(i+2,[])]})
 t=time.perf_counter();q,_=model.predict_quantiles(inputs,prediction_length=2,quantile_levels=[.1,.5,.9],batch_size=32);inference_seconds=time.perf_counter()-t
 rows=[]
 for task,qt in zip(tasks,q):
  quant=np.clip(qt.detach().cpu().numpy()[0],-1,1)
  for h in [1,2]:
   actual=task['truth'][h-1]
   for method in ['recent','harmonic','chronos2']:
    point=task['latest_ndvi'] if method=='recent' else task['harmonic'][h-1] if method=='harmonic' else float(quant[h-1,1])
    rows.append({'cell_id':task['cell_id'],'origin':task['origin'],'target_start':(pd.Timestamp(task['origin'])+pd.Timedelta(days=15*(h-1))).strftime('%Y-%m-%d'),'target_end':(pd.Timestamp(task['origin'])+pd.Timedelta(days=15*h)).strftime('%Y-%m-%d'),'horizon_days':15*h,'method':method,'prediction':float(point),'q10':float(quant[h-1,0]) if method=='chronos2' else None,'q90':float(quant[h-1,2]) if method=='chronos2' else None,'actual':actual,'latest_age_days':task['latest_age_days'],'truth_scenes':task['truth_scenes'][h-1]})
 pred=pd.DataFrame(rows);pred['target_scene_count']=pred.truth_scenes.map(len)
 history_lookup={(t['cell_id'],t['origin']):t for t in tasks}
 for field in ['history_observed_bins','history_total_bins','input_fill_fraction']:pred[field]=[history_lookup[(r.cell_id,r.origin)][field] for _,r in pred.iterrows()]
 # Baseline intervals are calibrated only on 2024 residuals, then frozen for 2025.
 for method in ['recent','harmonic']:
  for h in [15,30]:
   cal=pred[(pred.method==method)&(pred.horizon_days==h)&pred.origin.str.startswith('2024')&pred.actual.notna()]
   radius=float(np.quantile(abs(cal.prediction-cal.actual),.8,method='higher')) if len(cal) else np.nan
   ix=(pred.method==method)&(pred.horizon_days==h)
   pred.loc[ix,'q10']=np.clip(pred.loc[ix,'prediction']-radius,-1,1)
   pred.loc[ix,'q90']=np.clip(pred.loc[ix,'prediction']+radius,-1,1)
 pred.to_csv(OUT/'predictions.csv',index=False,encoding='utf-8-sig')
 metrics=[]
 for (year,h,method),g in pred.assign(year=pred.origin.str[:4]).groupby(['year','horizon_days','method']):
  n_all=len(g);g=g[g.actual.notna()];error=g.prediction-g.actual
  per_origin=g.assign(ae=abs(error)).groupby('origin').ae.mean()
  # Descriptive uncertainty by release-date clusters; six adjacent cells are not independent.
  rng=np.random.default_rng(20261126);origin_values=per_origin.to_numpy();n_origin=len(origin_values);boot=[]
  for _ in range(2000):
   starts=rng.integers(0,n_origin,size=math.ceil(n_origin/2)) if n_origin else []
   ix=np.array([(int(s)+k)%n_origin for s in starts for k in [0,1]])[:n_origin]
   boot.append(float(origin_values[ix].mean()) if n_origin else np.nan)
  metrics.append({'year':year,'horizon_days':h,'method':method,'candidate_targets':n_all,'n':len(g),'missing_target_rate':1-len(g)/n_all,'origin_count':len(per_origin),'mae':float(abs(error).mean()),'rmse':float(np.sqrt((error**2).mean())),'coverage80':float(((g.actual>=g.q10)&(g.actual<=g.q90)).mean()),'mean_width':float((g.q90-g.q10).mean()),'origin_mean_mae':float(per_origin.mean()),'origin_bootstrap95':np.quantile(boot,[.025,.975]).tolist(),'bootstrap_block_length_origins':2,'interval_evaluation':'calibration_in_sample' if year=='2024' and method!='chronos2' else 'held_out_descriptive','independence':'circular two-origin block bootstrap; adjacent cells grouped; descriptive only'})
 detail=[]
 for (year,h,method,cid),g in pred.assign(year=pred.origin.str[:4]).groupby(['year','horizon_days','method','cell_id']):
  validg=g[g.actual.notna()];detail.append({'year':year,'horizon_days':h,'method':method,'cell_id':cid,'candidate':len(g),'observable':len(validg),'mae':float(abs(validg.prediction-validg.actual).mean())})
 dump(OUT/'cell_metrics.json',clean(detail))
 strata=[]
 for (year,h,method,count),g in pred[pred.actual.notna()].assign(year=pred.origin.str[:4],scene_group=np.where(pred[pred.actual.notna()].target_scene_count>=2,'2+','1')).groupby(['year','horizon_days','method','scene_group']):
  strata.append({'year':year,'horizon_days':h,'method':method,'scene_count_group':count,'n':len(g),'mae':float(abs(g.prediction-g.actual).mean())})
 dump(OUT/'observability_metrics.json',clean(strata))
 dump(OUT/'metrics.json',clean(metrics))
 provpath=Path(model_path)/'model_provenance.json'
 provenance=json.loads(provpath.read_text()) if is_local and provpath.exists() else {'repo':str(model_path),'revision':kwargs.get('revision'),'external_local_model':is_local}
 provenance['chronos_forecasting_version']=importlib.metadata.version('chronos-forecasting')
 if is_local:provenance['actual_weight_sha256']=hashlib.sha256((Path(model_path)/'model.safetensors').read_bytes()).hexdigest()
 dump(OUT/'model_run.json',{'model':provenance,'device':'cpu','torch_threads':4,'python':platform.python_version(),'torch':torch.__version__,'load_seconds':load_seconds,'inference_seconds':inference_seconds,'forecast_tasks':len(tasks),'candidate_tasks':candidates,'rejected_stale_or_short':rejected,'input_gap_fill':'harmonic regression fitted only to observations before each origin','target':'median of usable scene-level median NDVI in [origin+15d, origin+30d)','calibration_year':2024,'test_year':2025,'selection_rule':'all eligible May to September releases; no selection by forecast error'})
 run_record=json.loads((OUT/'model_run.json').read_text(encoding='utf-8'))
 run_record.update({'target':'h1: median usable scene NDVI in [origin,origin+15d); h2: [origin+15d,origin+30d)', 'analysis_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'protocol_sha256':hashlib.sha256((HERE/'experiment_protocol.json').read_bytes()).hexdigest(),'historical_availability':'retrospective only; Chronos-2 was publicly released after the July 2025 case'})
 dump(OUT/'model_run.json',run_record)
 # Illustrative case conditioned on target observability, never selected by error.
 eligible=pred[(pred.method=='chronos2')&(pred.horizon_days==30)&(pred.origin>='2025-07-01')&(pred.origin<'2025-08-01')&pred.actual.notna()]
 origin=eligible.origin.min();event=pred[(pred.origin==origin)&(pred.method=='chronos2')&(pred.horizon_days==30)].copy()
 tasks_out=[]
 for _,r in event.iterrows():
  history=df[(df.cell_id==r.cell_id)&(df.dt<pd.Timestamp(origin))&df.ndvi.notna()].sort_values('dt')
  latest=history.iloc[-1];delta=float(r.prediction-latest.ndvi);width=float(r.q90-r.q10)
  # A transparent evidence-priority score; explicitly not a calibrated hazard probability.
  score=abs(delta)+.5*width+.005*float(r.latest_age_days)
  c=next(c for c in cells if c['id']==r.cell_id)
  tasks_out.append({'task_id':f'MG-{origin.replace("-","")}-{r.cell_id}','cell_id':r.cell_id,'name':c['name'],'origin':origin,'target_start':r.target_start,'target_end':r.target_end,'prediction_ndvi':float(r.prediction),'q10':float(r.q10),'q90':float(r.q90),'latest_ndvi':float(latest.ndvi),'latest_date':latest.date,'latest_scene':latest.scene_id,'predicted_change':delta,'score':score,'actual':clean(r.actual),'truth_scenes':r.truth_scenes,'center':c['center'],'status':'candidate_not_scheduled','evidence_kind':'public_satellite_hindcast','field_verification':'not_performed','question':'复拍地表覆盖与裸露区域，核对施工活动、季节变化和影像质量；不能仅凭NDVI认定治理效果。','water_context_ha':clean(latest.water_ha)})
 tasks_out.sort(key=lambda x:x['score'],reverse=True)
 version=hashlib.sha256(Path(__file__).read_bytes()+(HERE/'experiment_protocol.json').read_bytes()+''.join(sorted(df.crop_sha256.unique())).encode()).hexdigest()[:10]
 for rank,t in enumerate(tasks_out,1):
  t['priority_rank']=rank;t['analysis_version']=version;t['task_id']+='-'+version
 release=[]
 for cell in cells:
  past=series[cell['id']][:list(ends.strftime('%Y-%m-%d')).index(origin)+1];count=int(np.isfinite(past).sum())
  h=df[(df.cell_id==cell['id'])&(df.dt<pd.Timestamp(origin))&df.ndvi.notna()]
  age=int((pd.Timestamp(origin)-h.dt.max()).days) if len(h) else None
  release.append({'cell_id':cell['id'],'published':any(t['cell_id']==cell['id'] for t in tasks_out),'observed_history_bins':count,'latest_age_days':age,'reason':'published' if any(t['cell_id']==cell['id'] for t in tasks_out) else 'short_history' if count<20 else 'stale_observation'})
 dump(OUT/'release_status.json',release)
 dump(OUT/'tasks.json',tasks_out)
 dump(OUT/'tasks.geojson',{'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'Point','coordinates':t['center']},'properties':t} for t in tasks_out]})
 dump(OUT/'forecast.json',{'forecast_id':'MG-S2-'+origin.replace('-',''),'origin':origin,'horizon_days':30,'model':provenance,'native_steps_days':[15,30],'frame_step_hours':8,'frame_count':90,'frame_type':'display_interpolation_of_window_statistics','layers':{'vegetation':'ndvi_proxy_hindcast_only','water':'observed_candidates_only','deformation':'not_connected','temperature':'not_connected'},'tasks':tasks_out})
 return pred,metrics,tasks_out,series,ends

def figures(df,maps,pred,metrics,tasks,series,ends):
 origin=tasks[0]['origin'];scene=tasks[0]['latest_scene'];m=maps[scene];b=m['bounds']
 fig,ax=plt.subplots(figsize=(10,4.8));ax.imshow(m['rgb'],extent=[b[0],b[2],b[1],b[3]],origin='upper')
 for c in cells:
  xy=np.array(c['utm']);ax.add_patch(Polygon(xy,fill=False,edgecolor='white',linewidth=1.2));ax.text(xy[:,0].mean(),xy[:,1].mean(),c['id'],color='white',fontsize=10,ha='center',bbox={'facecolor':'#172937','alpha':.7,'edgecolor':'none','pad':2})
 ax.set_xlabel('UTM 51N 东向坐标 / m');ax.set_ylabel('北向坐标 / m');fig.set_size_inches(6.8,3.35);fig.tight_layout();savefig(fig,'01_research_area')
 # A background without labels for the interactive map, with exact projected extent saved.
 plt.imsave(FIG/'map_background.png',m['rgb'])
 dump(OUT/'map_geometry.json',{'bounds_utm':b,'cells':cells,'scene':scene,'image':'figures/map_background.png'})
 fig,axs=plt.subplots(1,2,figsize=(6.8,3.25))
 labels={'recent':'最近有效值','harmonic':'季节谐波基线','chronos2':'Chronos-2'};colors=['#687987','#318b87','#bd6c42']
 test=[r for r in metrics if r['year']=='2025' and r['horizon_days']==30];test=sorted(test,key=lambda x:['recent','harmonic','chronos2'].index(x['method']))
 for i,r in enumerate(test):
  g=pred[(pred.origin.str.startswith('2025'))&(pred.horizon_days==30)&(pred.method==r['method'])&pred.actual.notna()]
  errors=abs(g.prediction-g.actual);means=g.assign(ae=errors).groupby('origin').ae.mean()
  axs[0].scatter(np.full(len(means),i)+np.linspace(-.12,.12,len(means)),means,color=colors[i],s=16,alpha=.6,marker=['o','s','^'][i])
  lo,hi=r['origin_bootstrap95'];axs[0].errorbar(i,r['origin_mean_mae'],yerr=[[max(0,r['origin_mean_mae']-lo)],[max(0,hi-r['origin_mean_mae'])]],fmt='_',ms=16,color='#172c38',capsize=4)
  axs[1].plot(i,r['coverage80'],marker=['o','s','^'][i],color=colors[i],ms=7);axs[1].text(i,r['coverage80']+.045,f'{r["coverage80"]:.2f}',ha='center',fontsize=8)
 for a in axs:
  a.set_xticks(range(3),[labels[r['method']] for r in test],fontsize=8);a.grid(axis='y',alpha=.2);a.set_axisbelow(True)
 axs[0].set_ylabel('按起报日期汇总的 NDVI MAE');axs[0].set_ylim(bottom=0);axs[1].set_ylabel('区间实际覆盖率')
 axs[1].axhline(.8,color='#444',ls='--',lw=1);axs[1].set_ylim(0,1.12)
 fig.tight_layout();savefig(fig,'02_backtest')
 t=tasks[0];sub=df[(df.cell_id==t['cell_id'])&(df.date>='2024-04-01')&df.ndvi.notna()]
 fig,ax=plt.subplots(figsize=(10,3.6));ax.plot(pd.to_datetime(sub.date),sub.ndvi,'o-',color='#60717b',markersize=3,lw=.8,label='有效遥感观测')
 er=pred[(pred.origin==origin)&(pred.cell_id==t['cell_id'])&(pred.method=='chronos2')].sort_values('horizon_days');x=pd.to_datetime(er.target_end)
 ax.errorbar(x,er.prediction,yerr=[er.prediction-er.q10,er.q90-er.prediction],fmt='s',capsize=5,color='#bd6c42',label='预测窗口统计及名义80%区间')
 ax.axvline(pd.Timestamp(origin),color='#333',ls='--',lw=1,label='回放起报时点');ax.set_ylim(-.15,1);ax.set_ylabel('NDVI');ax.legend(fontsize=7,loc='upper left');fig.set_size_inches(6.8,3.2);fig.autofmt_xdate();fig.tight_layout();savefig(fig,'03_case_timeline')
 # Architecture figure describes the actual contract, not claimed operational deployment.
 fig,ax=plt.subplots(figsize=(10,2.8));ax.set_xlim(0,10);ax.set_ylim(0,3);ax.axis('off')
 boxes=[(.1,'公开观测与元数据','产品编号 时间 掩膜'),(2.6,'质量控制与指标','NDVI 疑似水体'),(5.1,'预测与核查建议','原生数值 区间 任务'),(7.6,'页面与周期报告','同版本回查 结果复盘')]
 for x,title,sub in boxes:
  ax.add_patch(plt.Rectangle((x,.9),2.2,1.3,fc='#edf2f5',ec='#8494a1',lw=1));ax.text(x+1.1,1.75,title,ha='center',fontsize=10);ax.text(x+1.1,1.25,sub,ha='center',fontsize=8)
  if x<7:ax.annotate('',xy=(x+2.48,1.55),xytext=(x+2.21,1.55),arrowprops={'arrowstyle':'->','color':'#60717b'})
 fig.set_size_inches(6.8,1.8);fig.tight_layout();savefig(fig,'00_architecture')

def savefig(fig,name):
 try:
  from visual_qa import audit_layout
  dump(FIG/(name+'_audit.json'),audit_layout(fig))
 except ImportError:pass
 for suffix in ['png','svg','pdf']:fig.savefig(FIG/(name+'.'+suffix),dpi=300)
 from PIL import Image
 with Image.open(FIG/(name+'.png')) as im:im.convert('L').save(FIG/(name+'_gray.png'))
 plt.close(fig)

if __name__=='__main__':
 t=time.perf_counter();df,maps,scenes=observations();print('observations',len(df),'scenes',len(scenes),flush=True)
 pred,metrics,tasks,series,ends=model_backtest(df);print('backtest complete',flush=True)
 profile_script=Path('C:/Users/55/.codex/skills/scipilot-figure-skill/scripts')
 if profile_script.exists():
  sys.path.insert(0,str(profile_script))
  from profile_data import profile_data,render_report
  (OUT/'data_profile.md').write_text(render_report(profile_data(str(OUT/'predictions.csv'),group_cols=['method','horizon_days'])),encoding='utf-8')
 figures(df,maps,pred,metrics,tasks,series,ends)
 summary={'scene_count':len(scenes),'scene_first':min(s['date'] for s in scenes),'scene_last':max(s['date'] for s in scenes),'cell_observations':len(df),'usable_ndvi':int(df.ndvi.notna().sum()),'usable_water':int(df.water_ha.notna().sum()),'event_origin':tasks[0]['origin'],'selected_task':tasks[0],'elapsed_seconds':time.perf_counter()-t,'metrics':metrics}
 dump(OUT/'summary.json',clean(summary))
 print(json.dumps(clean(summary),ensure_ascii=False,indent=2),flush=True)
