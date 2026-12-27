"""Resumable native crop transfer. Assets are restricted to the approved data hosts."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import re
import os
from urllib.error import HTTPError
from urllib.request import Request
from urllib.parse import urlencode
import threading
import time
from tools.cog_tiles import Tiles, Pool
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.catalogue import BASE, BOX, ROOT, TLS, read, save, sat, fetch

STORE = BASE / 'native'
BANDS = {'s2': ('SCL','B03','B04','B08'), **sat.HLS_BANDS}
lock = threading.Lock()
tokens = {}


def mirror_index(source):
    """Check all items in the tile, including gaps and dates before advertised coverage."""
    collection = 'hls2-'+source[4:]
    url = sat.PLANETARY+'/stac/v1/search?'+urlencode(dict(collections=collection,
            bbox=','.join(map(str,BOX)),limit=1000,fields='id,properties.datetime'))
    result = fetch(url)
    if any(link.get('rel')=='next' for link in result.get('links',[])) or len(result['features'])>=1000:
        raise RuntimeError('Mirror inventory requires pagination')
    ids = {item['id'] for item in result['features']}
    candidates=[r for r in read(BASE/'catalogue.json')['passes'] if r['source']==source and r['id'] not in ids]
    def check(r):
        catalog = sat.PLANETARY+'/stac/v1/collections/'+collection+'/items/'+key(r)
        try:
            with Pool().open(catalog) as result:
                return (key(r), result.status)
        except HTTPError as exc:
            exc.close()
            return (key(r),exc.code)
        except OSError:
            return (key(r),None)
    with ThreadPoolExecutor(7) as pool:
        checked = dict(pool.map(check,candidates))
    save(BASE/(source+'-mirror.json'),dict(time=datetime.now(timezone.utc).isoformat(),url=url,
        hits=len(ids),lookup=checked))
    print(source, len(candidates), 'not listed,',list(checked.values()).count(404),'confirmed absent')


def earthdata():
    if os.getenv('MINEGREEN_USE_NASA')!='1':
        return None
    token = os.getenv('EARTHDATA_TOKEN')
    path = ROOT/'.work/earthdata.token'
    if not token and path.is_file():
        token = path.read_text(encoding='utf-8-sig').strip()
    if not token:
        raise ValueError('请先在本机配置 Earthdata 令牌')
    return token


def verify_blobs(source):
    # A handful of published files have no corresponding STAC entry. Probe the actual asset.
    path = BASE/(source+'-mirror.json')
    report = read(path)
    rows = [r for r in read(BASE/'catalogue.json')['passes'] if r['source']==source and
            not (STORE/key(r)/'scene.json').exists()]
    def probe(row):
        ident=key(row)
        date=row['acquired_utc'][:10].replace('-','/')
        href=f"https://{sat.HLS_MIRROR_HOST}/hls2/{source[4:].upper()}/51/T/WG/{date}/{ident}/{ident}.B04.tif"
        req=Request(href+'?'+signature(source),headers={'Range':'bytes=0-15'})
        for attempt in range(3):
            try:
                with sat._OPENER.open(req) as res:
                    res.read(16)
                    return ident,res.status
            except HTTPError as exc:
                exc.close()
                if exc.code==404 or attempt==2:
                    return ident,exc.code
            except OSError:
                if attempt==2:
                    return ident,None
            time.sleep(1+attempt)
    with ThreadPoolExecutor(10) as pool:
        report['blob_status']=dict(pool.map(probe,rows))
    report['verified']=datetime.now(timezone.utc).isoformat()
    save(path,report)
    from collections import Counter
    print(source,Counter(report['blob_status'].values()),flush=True)


def signature(source):
    with lock:
        collection = sat.S2_COLLECTION if source == 's2' else 'hls2-' + source[4:]
        if tokens.get(collection,(0,''))[0] < time.time()+120:
            entry = fetch(sat.PLANETARY+'/sas/v1/token/'+collection)
            expires = datetime.fromisoformat(entry['msft:expiry'].replace('Z','+00:00')).timestamp()
            tokens[collection] = (expires,entry['token'])
        return tokens[collection][1]


def key(r):
    ident = r.get('asset_item_id') or r['id']
    if not re.fullmatch(r'[A-Z0-9_.av-]+',ident) or '..' in ident:
        raise ValueError('Unexpected product identifier')
    return ident


def load_old():
    old = {}
    for p in [*ROOT.glob('data/xilutian21/imagery/data/imported/*/scene.json'),
              *ROOT.glob('data/remote23/native/*/scene.json')]:
        scene = read(p)
        if all(n in scene['bands'] and (p.parent/scene['bands'][n]['file']).is_file()
               and sat._sha(p.parent/scene['bands'][n]['file']) == scene['bands'][n]['sha256']
               for n in BANDS['s2']):
            old[scene['item_id']]=p
    return old


def component(r, band):
    source, ident = r['source'], key(r)
    path = STORE / ident
    path.mkdir(exist_ok=True, parents=True)
    pc = source=='s2' and r.get('mirror')=='planetary-computer'
    target = path/(band+'.json')
    if target.is_file():
        saved = read(target)
        if (path/saved['file']).exists() and sat._sha(path/saved['file']) == saved['sha256']:
            return saved
    for attempt in range(3):
        try:
            if band == 'angles':
                url = r['xml']
                sat._checked_url(url,{sat.PC_S2_HOST} if pc else sat.ASSET_HOSTS['s2'])
                if pc:
                    if not url.endswith('/MTD_TL.xml') or '/'+r['id']+'.SAFE/' not in url:
                        raise ValueError('Invalid SAFE XML')
                elif not url.endswith('/'+ident+'/granule_metadata.xml'):
                    raise ValueError('Invalid angle metadata URL')
                with sat._OPENER.open(url+'?'+signature(source) if pc else url,timeout=45) as res:
                    data = res.read(16_000_000)
                from xml.etree import ElementTree as ET
                if not ET.fromstring(data).tag.endswith('Level-2A_Tile_ID'):
                    raise ValueError('Invalid angle metadata XML')
                file = path/'angles.xml'
                file.write_bytes(data)
                result = dict(file=file.name, url=url, sha256=sat._sha(file))
            else:
                asset = r['assets'][band]
                query = signature(source) if pc else None
                token = earthdata() if source!='s2' else None
                if source!='s2' and not token:
                    date = r['acquired_utc'][:10].replace('-','/')
                    href = f"https://{sat.HLS_MIRROR_HOST}/hls2/{source[4:].upper()}/51/T/WG/{date}/{ident}/{ident}.{band}.tif"
                    asset = {**asset,'authoritative_href':asset['href'],'href':href}
                    query = signature(source)
                _, result = sat._crop_band(path, band, asset, BOX, token, query, tiles=Tiles, pc_s2=pc)
            save(target,result)
            return result
        except Exception as e:
            if attempt==2 or isinstance(e,ValueError) or '404' in str(e):
                raise
            time.sleep(1+attempt)


def download(r, pool):
    directory = STORE/key(r)
    parts = list(BANDS[r['source']])
    if r['source']=='s2':
        parts.append('angles')
    submitted = {n:pool.submit(component,r,n) for n in parts}
    bands = {}
    errors = {}
    for n,f in submitted.items():
        try:
            bands[n]=f.result()
        except Exception as e:
            errors[n]=str(e).split('?')[0][:160]
    if errors:
        save(directory/'error.json',errors)
        return str(errors)[:140]
    angles = bands.pop('angles',None)
    save(directory/'scene.json',dict(item_id=r['id'],scene_id=key(r),acquired_utc=r['acquired_utc'],
                bbox_wgs84=BOX, source=r['source'], bands=bands,angles=angles,
                asset_catalog=r.get('asset_catalog'),boa_offset_applied=r.get('boa_offset_applied')))
    return 'ok'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,default=16)
    parser.add_argument('--full-s2',action='store_true',help='Include blue, red edge and SWIR for map and plot assessment')
    parser.add_argument('--source', choices=list(BANDS))
    parser.add_argument('--limit',type=int)
    parser.add_argument('--check',action="store_true")
    parser.add_argument('--index',action='store_true',help='Recheck mirror gaps by exact granule ID')
    parser.add_argument('--probe',action='store_true',help='Check blobs even when missing in STAC')
    parser.add_argument('--nasa',action='store_true',help='Use a local Earthdata token for missing assets')
    parser.add_argument('--since',default='2018')
    parser.add_argument('--until',default='2026')
    args=parser.parse_args()
    sat._OPENER=Pool()
    if args.full_s2:
        BANDS['s2']=tuple(sat.S2_BANDS)
    if args.index:
        for source in sat.HLS_BANDS:
            mirror_index(source)
        return
    if args.probe:
        for source in sat.HLS_BANDS:
            verify_blobs(source)
        return
    if args.nasa:
        os.environ['MINEGREEN_USE_NASA']='1'
        earthdata()
    old = load_old()
    absent = set()
    for source in sat.HLS_BANDS:
        path = BASE/(source+'-mirror.json')
        if path.exists() and not args.nasa:
            absent.update(k for k,v in read(path).get('blob_status',{}).items() if v==404)
    rows = [r for r in read(BASE/'catalogue.json')['passes'] if r['id'] not in old and
            r['id'] not in absent and
            args.since <= r['acquired_utc'][:4] <= args.until and
            (not args.source or r['source']==args.source) and
            (args.check or not (STORE/key(r)/'scene.json').is_file())]
    # Prioritise productive-season gaps, then finish the complete all-season inventory.
    def order(r):
        date=r['acquired_utc'][:10]
        return (r['source']!='s2',not (5<=int(date[5:7])<=10),date[:4] not in ('2025','2021'),
                (r.get('cloud_cover') or 0)>60, date)
    rows=sorted(rows,key=order)[:args.limit]
    print('Pending',len(rows),'verified previous S2',len(old), flush=True)
    t=time.time()
    failures=0
    with ThreadPoolExecutor(args.workers) as io, ThreadPoolExecutor(max(3,args.workers//3)) as scenes:
        futures={scenes.submit(download,r,io):key(r) for r in rows}
        for i,job in enumerate(as_completed(futures),1):
            result=job.result()
            failures+=int(result!='ok')
            if result!='ok' or i%10==0 or i<4:
                print(i,round(time.time()-t),futures[job],result,flush=True)
    print('Finished',len(rows),'failed',failures)


if __name__=='__main__':
    main()
