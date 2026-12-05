"""Isolated, callable adapters for the five forecast engines. JSON in / JSON out."""
from pathlib import Path
import sys,os,argparse,json,time,hashlib,importlib.metadata,warnings
HERE=Path(__file__).resolve().parent;WORK=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)
parser=argparse.ArgumentParser();parser.add_argument('--model',required=True,choices=['kalman','sarima','chronos2','tirex2','flowstate']);parser.add_argument('--input',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
dep=WORK/'tmp'/('flowstate_deps' if args.model=='flowstate' else 'mineguard_case_deps')
if dep.exists():sys.path.insert(0,str(dep))
if args.model=='tirex2' and (WORK/'tmp/tirex2_deps').exists():sys.path.insert(0,str(WORK/'tmp/tirex2_deps'))
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TORCHDYNAMO_DISABLE']='1'
import numpy as np
request=json.loads(Path(args.input).read_text(encoding='utf-8'));steps=int(request['horizon_steps']);rows=request['series']
if not 1<=steps<=400 or not rows:raise ValueError('Invalid horizon or empty series')
start=time.perf_counter();outputs=[];details={};z=1.2815515655446004
def output(cid,quantiles,meta=None):
    q=np.asarray(quantiles,dtype=float)
    if q.shape!=(3,steps) or not np.isfinite(q).all():raise ValueError(f'Invalid forecast shape or values: {q.shape}')
    crossings=int(np.any(np.diff(q,axis=0)<0,axis=0).sum());q=np.sort(np.clip(q,-1,1),axis=0)
    outputs.append({'cell_id':cid,'q10':q[0].tolist(),'q50':q[1].tolist(),'q90':q[2].tolist(),'quantile_crossings_before_rearrangement':crossings,**(meta or {})})
for row in rows:
    values=np.asarray(row['filled_values'],dtype=float)
    if len(values)<16 or not np.isfinite(values).all():raise ValueError('Input needs at least 16 finite context values')

if args.model=='kalman':
    for row in rows:
        y=np.array([np.nan if x is None else x for x in row['values']]);valid=y[np.isfinite(y)]
        measurement=max(float(np.median(np.diff(valid)**2)/2),.0001)
        F=np.array([[1.,1.],[0.,.92]]);H=np.array([1.,0.]);Q=np.diag([measurement*.1,measurement*.01]);state=np.array([valid[0],0.]);P=np.diag([measurement,measurement/10])
        for observed in y:
            state=F@state;P=F@P@F.T+Q
            if np.isfinite(observed):
                gain=P@H/(H@P@H+measurement);state=state+gain*(observed-H@state);P=(np.eye(2)-np.outer(gain,H))@P
        med=[];sd=[]
        for _ in range(steps):state=F@state;P=F@P@F.T+Q;med.append(state[0]);sd.append(np.sqrt(P[0,0]+measurement))
        med=np.array(med);sd=np.array(sd);output(row['cell_id'],[med-z*sd,med,med+z*sd],{'measurement_variance':measurement})
    details={'implementation':'local linear trend Kalman filter with damped weekly slope','uses_missing_values':True,'parameters':{'slope_damping':.92,'process_variance_ratios':[.1,.01]}}
elif args.model=='sarima':
    from statsmodels.tsa.statespace.sarimax import SARIMAX
    for row in rows:
        y=np.array([np.nan if x is None else x for x in row['values']])
        with warnings.catch_warnings(record=True) as caught:
            fit=SARIMAX(y,order=(1,0,0),seasonal_order=(1,0,0,52),trend='c',enforce_stationarity=True,enforce_invertibility=True).fit(disp=False,maxiter=150)
        pred=fit.get_forecast(steps);ci=np.asarray(pred.conf_int(alpha=.2));output(row['cell_id'],[ci[:,0],pred.predicted_mean,ci[:,1]],{'converged':bool(fit.mle_retvals.get('converged')),'aic':float(fit.aic),'warnings':list(dict.fromkeys(str(w.message) for w in caught))})
    details={'implementation':'statsmodels SARIMAX','order':[1,0,0],'seasonal_order':[1,0,0,52],'package_version':importlib.metadata.version('statsmodels'),'uses_missing_values':True}
else:
    import torch
    torch.set_num_threads(4);torch.manual_seed(20261126)
    folder={'chronos2':'chronos-2','tirex2':'tirex-2','flowstate':'flowstate-r1.1'}[args.model]
    model_path=Path(os.environ.get('MINEGUARD_'+args.model.upper()+'_MODEL',str(WORK/'tmp/mineguard_models'/folder)))
    if not model_path.is_dir():raise FileNotFoundError(str(model_path))
    provenance=json.loads((model_path/'model_provenance.json').read_text(encoding='utf-8'))
    details={'checkpoint':provenance,'torch_version':torch.__version__,'device':'cpu','threads':4,'torch_compile':False,'TORCHDYNAMO_DISABLE':'1'}
    if args.model=='chronos2':
        from chronos import Chronos2Pipeline
        model=Chronos2Pipeline.from_pretrained(str(model_path),device_map='cpu',local_files_only=True)
        qs,_=model.predict_quantiles([np.array(r['filled_values'],dtype='float32') for r in rows],prediction_length=steps,quantile_levels=[.1,.5,.9],batch_size=8)
        for row,q in zip(rows,qs):output(row['cell_id'],q.detach().cpu().numpy()[0].T)
        details['package_version']=importlib.metadata.version('chronos-forecasting')
    elif args.model=='tirex2':
        from tirex2 import load_model,TimeseriesType
        model=load_model(model_path,device='cpu',compile=False,use_flex_attention=False)
        ts=[TimeseriesType(target=torch.tensor(r['filled_values'],dtype=torch.float32).unsqueeze(0),past_covariates=None,future_covariates=None) for r in rows]
        with torch.inference_mode():forecasts=model.forecast(ts,prediction_length=steps,output_type='numpy')
        for row,q in zip(rows,forecasts):output(row['cell_id'],np.asarray(q)[0,[0,4,8],:])
        details['package_version']=importlib.metadata.version('tirex-2')
    else:
        from tsfm_public import FlowStateForPrediction
        model=FlowStateForPrediction.from_pretrained(str(model_path),local_files_only=True).to('cpu').eval()
        if not np.allclose(model.config.quantiles,[.1,.2,.3,.4,.5,.6,.7,.8,.9]):raise ValueError('Unexpected FlowState quantile axis')
        x=torch.tensor([r['filled_values'] for r in rows],dtype=torch.float32).unsqueeze(-1)
        with torch.inference_mode():raw=model(x,scale_factor=.46,prediction_length=steps,batch_first=True,prediction_type='median').quantile_outputs.detach().cpu().numpy()
        if raw.ndim!=4 or raw.shape[1]!=9 or raw.shape[2]<steps or raw.shape[3]!=1:raise ValueError(f'FlowState returned invalid quantile shape: {raw.shape}')
        for row,q in zip(rows,raw):output(row['cell_id'],q[[0,4,8],:steps,0])
        details.update({'package_version':importlib.metadata.version('granite-tsfm'),'scale_factor':.46,'sampling':'weekly','quantile_axis':model.config.quantiles,'raw_output_shape':list(raw.shape)})

result={'model':args.model,'horizon_steps':steps,'native_period_days':request['native_period_days'],'origin':request['origin'],'elapsed_seconds':time.perf_counter()-start,'outputs':outputs,'details':details,'input_sha256':hashlib.sha256(Path(args.input).read_bytes()).hexdigest(),'postprocess':'monotone sorting of 10/50/90 quantiles and clipping to NDVI [-1,1]'}
path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');print(args.model,'ready',len(outputs),'series',steps,'steps',round(result['elapsed_seconds'],2),'seconds',flush=True)
