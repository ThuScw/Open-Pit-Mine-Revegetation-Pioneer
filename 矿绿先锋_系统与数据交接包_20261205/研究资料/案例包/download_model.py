"""Optional explicit download of the frozen public model (~478 MB)."""
from pathlib import Path
import urllib.request,hashlib,json,datetime,argparse
REVISION='29ec3766d36d6f73f0696f85560a422f50e8498c'
WEIGHT_SHA='ddcda3c7508bf2528087723e98a20707cc04b7f370ae275a9fd88078ddba4f42'
def main():
    p=argparse.ArgumentParser();p.add_argument('--destination',default='models/chronos-2');args=p.parse_args()
    dest=Path(args.destination).resolve();dest.mkdir(parents=True,exist_ok=True)
    for name in ['config.json','model.safetensors']:
        target=dest/name
        if target.exists() and (name!='model.safetensors' or hashlib.sha256(target.read_bytes()).hexdigest()==WEIGHT_SHA):continue
        part=target.with_suffix(target.suffix+'.part');url=f'https://huggingface.co/amazon/chronos-2/resolve/{REVISION}/{name}'
        print('Downloading',name,flush=True)
        with urllib.request.urlopen(url,timeout=120) as src,part.open('wb') as out:
            while block:=src.read(4*1024*1024):out.write(block)
        if name=='model.safetensors' and hashlib.sha256(part.read_bytes()).hexdigest()!=WEIGHT_SHA:raise RuntimeError('模型哈希不匹配，未替换正式文件')
        part.replace(target)
    (dest/'model_provenance.json').write_text(json.dumps({'repo':'amazon/chronos-2','revision':REVISION,'retrieved':datetime.datetime.now(datetime.timezone.utc).isoformat(),'weight_sha256':WEIGHT_SHA},indent=2),encoding='utf-8')
    print('Ready:',dest)
if __name__=='__main__':main()
