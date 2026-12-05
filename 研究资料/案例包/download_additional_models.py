"""Download pinned public checkpoints; resume downloads via Hugging Face cache."""
from pathlib import Path
import os,sys,json,hashlib,datetime
HERE=Path(__file__).resolve().parent
DEPS=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)/'tmp/mineguard_case_deps'
if DEPS.exists():sys.path.insert(0,str(DEPS))
from huggingface_hub import snapshot_download
SPECS=[('NX-AI/TiRex-2','352636173653592b6dceb3fbeee9224ca97952a9','tirex-2','17760e4eee4c14e0d8bad8b9d9ce6f5076aaeeb9d956a88b8e95cf1493a1c176'),('ibm-granite/granite-timeseries-flowstate-r1','b80e0f1b1c2d90edebe3d4f243ad046a3f935daa','flowstate-r1.1','a4a745458cfef1cce84ef060a2e7fe515e40a2e5b0ea54fb079570a75f324862')]
for repo,revision,folder,expected in SPECS:
 out=HERE/'models'/folder
 snapshot_download(repo_id=repo,revision=revision,local_dir=out,allow_patterns=['config.json','model.safetensors'])
 digest=hashlib.sha256((out/'model.safetensors').read_bytes()).hexdigest()
 if digest!=expected:raise ValueError(folder+' weight SHA-256 mismatch')
 record={'repo':repo,'revision':revision,'retrieved_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'files':{'model.safetensors':{'sha256':digest,'bytes':(out/'model.safetensors').stat().st_size,'verified_against_hub':True},'config.json':{'sha256':hashlib.sha256((out/'config.json').read_bytes()).hexdigest()}}}
 (out/'model_provenance.json').write_text(json.dumps(record,indent=2),encoding='utf-8');print('READY',out)
