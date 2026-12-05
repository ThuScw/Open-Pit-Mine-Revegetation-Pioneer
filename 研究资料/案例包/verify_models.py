"""Validate the actual release outputs, time windows, inputs and provenance."""
from pathlib import Path
import json,hashlib,datetime,math
HERE=Path(__file__).resolve().parent;ROOT=HERE/'results';S=ROOT/'model_suite'
suite=json.loads((S/'model_suite.json').read_text(encoding='utf-8'));checks=[]
def check(condition,name):
 if not condition:raise AssertionError(name)
 checks.append(name)
check(suite['base_tasks_sha256']==hashlib.sha256((ROOT/'tasks.json').read_bytes()).hexdigest(),'model outputs match task release')
check({e['id'] for e in suite['engines']}=={'kalman','sarima','chronos2','tirex2','flowstate'},'five engines present')
for e in suite['engines']:
 key=e['id'];check(e['status']=='ready',key+' completed')
 check(e['native_span_days']==e['native_period_days']*e['native_steps'],key+' native span')
 check(e['horizon_days']<=e['native_span_days']<e['horizon_days']+e['native_period_days'],key+' requested day covered')
 for row in e['outputs']:
  check(all(len(row[q])==e['native_steps'] for q in ['q10','q50','q90']),key+' '+row['cell_id']+' shape')
  check(all(math.isfinite(a) and -1<=a<=1 for q in ['q10','q50','q90'] for a in row[q]),key+' '+row['cell_id']+' finite NDVI')
  check(all(a<=b<=c for a,b,c in zip(row['q10'],row['q50'],row['q90'])),key+' '+row['cell_id']+' ordered quantiles')
 if key!='chronos2':
  inp=json.loads((S/f'{key}_input.json').read_text(encoding='utf-8'));out=json.loads((S/f'{key}.json').read_text(encoding='utf-8'))
  check(out['input_sha256']==hashlib.sha256((S/f'{key}_input.json').read_bytes()).hexdigest(),key+' input hash')
  check(all(r['last_observation']<inp['origin'] for r in inp['series']),key+' observation cutoff')
  check(all(sum(x is not None for x in r['values'])==r['observed_bins'] for r in inp['series']),key+' missingness accounting')
 if key in ['tirex2','flowstate']:
  check(e['details']['checkpoint']['files']['model.safetensors']['verified_against_hub'],key+' official weight hash')
 if key=='sarima':check(all(r['converged'] for r in e['outputs']),'SARIMA convergence')
record={'verified_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'check_count':len(checks),'checks':checks,'code_sha256':{name:hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in ['model_worker.py','run_model_suite.py','server.py']}}
(S/'verification.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print('PASS',len(checks),'actual-release checks')
