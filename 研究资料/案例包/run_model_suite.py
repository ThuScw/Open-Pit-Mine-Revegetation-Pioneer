"""Run five registered forecast engines against the same historical release."""
from pathlib import Path
import sys,os,json,csv,subprocess,datetime,time,math,hashlib
HERE=Path(__file__).resolve().parent;WORK=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)
if (WORK/'tmp/mineguard_case_deps').exists():sys.path.insert(0,str(WORK/'tmp/mineguard_case_deps'))
import numpy as np,pandas as pd
BASE=Path(os.environ.get('MINEGUARD_BASE_RESULTS',str(HERE/'results')));OUT=Path(os.environ.get('MINEGUARD_RESULTS',str(HERE/'results/model_suite')));OUT.mkdir(parents=True,exist_ok=True)
tasks=json.loads((BASE/'tasks.json').read_text(encoding='utf-8'));origin=pd.Timestamp(tasks[0]['origin']);ids=[t['cell_id'] for t in tasks]
df=pd.read_csv(BASE/'observations.csv');df['dt']=pd.to_datetime(df['date']);df=df[(df.dt<origin)&df.ndvi.notna()]
epoch=origin-pd.Timedelta(days=7*math.ceil((origin-df.dt.min()).days/7));ends=pd.date_range(epoch+pd.Timedelta(days=7),origin,freq='7D');contexts=[]
def design(t):
    y=(pd.DatetimeIndex(t)-pd.Timestamp('2021-01-01')).days.to_numpy()/365.25
    return np.column_stack([np.ones(len(y)),y,np.sin(2*np.pi*y),np.cos(2*np.pi*y),np.sin(4*np.pi*y),np.cos(4*np.pi*y)])
for cid in ids:
    sub=df[df.cell_id==cid].copy();sub['bin']=((sub.dt-epoch).dt.days//7).astype(int);vals=np.full(len(ends),np.nan)
    for k,g in sub.groupby('bin'):vals[k]=g.ndvi.median()
    good=np.isfinite(vals);X=design(ends[good]);coef=np.linalg.solve(X.T@X+np.diag([0,.1,.1,.1,.1,.1]),X.T@vals[good]);filled=np.clip(design(ends)@coef,-1,1);filled[good]=vals[good]
    contexts.append({'cell_id':cid,'values':[float(v) if np.isfinite(v) else None for v in vals],'filled_values':filled.tolist(),'observed_bins':int(good.sum()),'total_bins':len(vals),'input_fill_fraction':float(1-good.mean()),'last_observation':sub.dt.max().strftime('%Y-%m-%d')})
specs=[('kalman','Kalman',7,1),('sarima','SARIMA',14,2),('chronos2','Chronos-2',30,2),('tirex2','TiRex-2',90,13),('flowstate','FlowState r1.1',365,53)]
suite={'origin':origin.strftime('%Y-%m-%d'),'base_tasks_sha256':hashlib.sha256((BASE/'tasks.json').read_bytes()).hexdigest(),'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'engines':[],'weekly_contexts':[{k:v for k,v in c.items() if k not in ['values','filled_values']} for c in contexts]}
for key,name,days,steps in specs:
    entry={'id':key,'name':name,'horizon_days':days,'native_span_days':steps*(15 if key=='chronos2' else 7),'status':'running','input_kind':'reuse_15d_validated_replay' if key=='chronos2' else 'weekly_public_observations'};suite['engines'].append(entry)
    try:
        if key=='chronos2':
            p=pd.read_csv(BASE/'predictions.csv');p=p[(p.origin==str(origin.date()))&(p.method=='chronos2')];outputs=[]
            for cid in ids:
                g=p[p.cell_id==cid].sort_values('horizon_days');outputs.append({'cell_id':cid,'q10':g.q10.tolist(),'q50':g.prediction.tolist(),'q90':g.q90.tolist()})
            result={'model':key,'origin':str(origin.date()),'native_period_days':15,'horizon_steps':2,'outputs':outputs,'details':json.loads((BASE/'model_run.json').read_text(encoding='utf-8')),'elapsed_seconds':0,'run_kind':'reuse_frozen_validated_run'}
            (OUT/f'{key}.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        else:
            request={'origin':str(origin.date()),'native_period_days':7,'horizon_steps':steps,'series':contexts,'gap_fill':'annual and semiannual harmonic fitted exclusively to pre-origin weekly observations'}
            inp=OUT/f'{key}_input.json';inp.write_text(json.dumps(request,ensure_ascii=False,indent=2),encoding='utf-8')
            log=OUT/f'{key}.log';print('running',key,flush=True)
            executable=os.environ.get('MINEGUARD_FLOWSTATE_PYTHON',sys.executable) if key=='flowstate' else sys.executable
            with log.open('w',encoding='utf-8') as f:done=subprocess.run([executable,'-X','utf8',str(HERE/'model_worker.py'),'--model',key,'--input',str(inp),'--output',str(OUT/f'{key}.json')],stdout=f,stderr=subprocess.STDOUT,timeout=1200,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if done.returncode:raise RuntimeError(log.read_text(encoding='utf-8',errors='replace')[-1800:])
            result=json.loads((OUT/f'{key}.json').read_text(encoding='utf-8'))
        entry.update({'status':'ready','native_period_days':result['native_period_days'],'native_steps':result['horizon_steps'],'elapsed_seconds':result['elapsed_seconds'],'outputs':result['outputs'],'details':result['details'],'validation':'local_2025_backtest' if key=='chronos2' else 'functional_run_on_public_observations','output_file':str((OUT/f'{key}.json').relative_to(OUT))})
        print('ready',key,flush=True)
    except Exception as exc:entry.update({'status':'failed','error':str(exc)});print('failed',key,str(exc)[-400:],flush=True)
    (OUT/'model_suite.json').write_text(json.dumps(suite,ensure_ascii=False,indent=2),encoding='utf-8')
if any(e['status']!='ready' for e in suite['engines']):raise SystemExit(1)
print('ALL FIVE MODEL ENGINES READY',flush=True)
