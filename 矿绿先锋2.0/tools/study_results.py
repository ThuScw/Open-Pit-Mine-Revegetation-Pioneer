"""Validate every overpass, make a public ledger and annual matched-season products."""
from collections import defaultdict
from pathlib import Path
import csv
import sys
import warnings
import hashlib
import numpy as np
import rasterio

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.catalogue import SOURCES, BASE, ROOT, read, save, sat
from tools.download_study import STORE, key, BANDS, load_old
from xilutian_fcover import zone_masks
from remote23 import change_summary, Archive, distribution

STUDY = ROOT/'data/xilutian21'
REMOTE = ROOT/'data/remote23'
sha = sat._sha
WINDOW = ['07-01','08-15']


def references():
    base = read(STUDY/'reference_manifest.json')
    remote = read(REMOTE/'sources.json')['sources']
    items=[]
    def add(name,period,version,path,url,expected=None):
        check=sha(path)
        if expected and check!=expected:
            raise ValueError('Reference checksum mismatch: '+path.name)
        items.append(dict(name=name,period=period,version=version,file=path.relative_to(ROOT).as_posix(),
                          url=url,sha256=check))
    for y in range(2018,2026):
        path=REMOTE/f'clcd{y}.tif'
        add('CLCD · 30 m',str(y),'1.0.5',path,remote['clcd']['url'],remote['clcd']['sha256'].get(path.name))
    path=REMOTE/'dsm.tif'
    add('Copernicus DSM','2011–2015','GLO-30 · AWS COG',path,remote['terrain']['url'],remote['terrain']['sha256'][path.name])
    for y,v in [(2020,'v100'),(2021,'v200')]:
        url=base['sources']['worldcover2021'].replace('2021',str(y)).replace('v200',v)
        path=STUDY/f'worldcover{y}.tif'
        add('ESA WorldCover',str(y),v,path,url,base['sha256'].get(path.name))
    for k in ['canopy_native','canopy_structure']:
        name = '原生高度' if k=='canopy_native' else '结构聚合 · 10 m'
        add('WRI / Meta '+name,'全球约八成影像在 2018–2020，本地年份未定','v1',STUDY/(k+'.tif'),
            base['sources']['canopy_native'],base['sha256'][k+'.tif'])
    for y in (2021,2025):
        path=BASE/f'io{y}.tif'
        if path.exists():
            with rasterio.open(path) as ds:
                add('Esri / Impact Observatory / Microsoft · 10 m',str(y),'v003',path,ds.tags()['source'])
    return items


def hls(scene, folder, masks, zones):
    nir='B05' if scene['source']=='hls-l30' else 'B8A'
    parts=[]
    grid=None
    for band in ('B04',nir,'Fmask'):
        meta=scene['bands'][band]
        with rasterio.open(folder/meta['file']) as ds:
            if grid is None:
                grid = (ds.shape,ds.crs,ds.transform)
                if grid not in masks:
                    masks[grid]=dict(zone_masks(zones,ds.profile))
            elif grid!=(ds.shape,ds.crs,ds.transform):
                raise ValueError('HLS grids differ')
            parts.append(ds.read(1))
    red,nir,qa=parts
    # Bits 0-5: cirrus, cloud, adjacent, shadow, snow/ice and water. Exclude high aerosol too.
    clear = ((qa & 63)==0) & ((qa >> 6)!=3) & (red>=0) & (nir>=0) & ((nir+red)>100)
    values=np.divide(nir.astype(float)-red,nir.astype(float)+red,out=np.full(qa.shape,np.nan),where=clear)
    def metric(mask):
        observed = values[mask & clear]
        return dict(n=int(observed.size),mean=round(float(observed.mean()),5) if observed.size else None)
    return metric(clear),{k:metric(mask) for k,mask in masks[grid].items() if mask is not None}


def inventory(catalogue):
    old=load_old()
    snap={}
    for row in read(STUDY/'fcover/comparison.json')['observations']:
        snap[row['item_id']]=(STUDY/'fcover',row)
    for folder in (REMOTE/'extra',BASE/'snap'):
        for p in folder.glob('*.json'):
            scene=read(p)
            snap[scene['item_id']]=(folder,scene)
    mirror={s:read(BASE/(s+'-mirror.json')) for s in SOURCES[1:]}
    zones=read(STUDY/'design_zones.geojson')['features']
    masks={}
    records=[]
    inputs=defaultdict(dict)
    for r in sorted(catalogue['passes'],key=lambda x:x['acquired_utc']):
        source,ident=r['source'],r['id']
        day=r['acquired_utc'][:10]
        folder=STORE/key(r)
        path=old.get(ident,folder/'scene.json')
        entry = dict(source=source,id=ident,utc=r['acquired_utc'],tile=r['tile'],alternate=r['alternate_products'],
                     version=ident.split('_N')[1][:4] if source=='s2' else '2.0',status='missing',reason='',
                     bands={},valid=None,zones={})
        records.append(entry)
        if not path.exists():
            err=folder/'error.json'
            entry['reason']=('CMR 有记录，公开镜像按编号查询返回 404' if mirror.get(source,{}).get('blob_status',{}).get(ident)==404
                             else '镜像目录无记录，影像请求未确认' if mirror.get(source,{}).get('lookup',{}).get(ident)==404
                             else '裁片未齐：'+','.join(read(err)) if err.exists() else '尚未下载')
            continue
        scene=read(path)
        if scene['item_id']!=ident:
            raise ValueError(ident)
        for name in BANDS[source]:
            meta=scene['bands'][name]
            if sha(path.parent/meta['file'])!=meta['sha256']:
                raise ValueError('Corrupt band '+ident+name)
            entry['bands'][name]=meta['sha256']
        if source=='s2':
            # Record the actual full-resolution assessment bands too. The original
            # SNAP inputs above can belong to an earlier crop of the same pass.
            entry['asset_id']=key(r)
            entry['platform']=r['platform']
            entry['orbit']=r['orbit']
            entry['catalog']=r['asset_catalog']
            for band in sat.S2_BANDS:
                native=read(folder/(band+'.json'))
                if native['href']!=r['assets'][band]['href'] or sha(folder/native['file'])!=native['sha256']:
                    raise ValueError('Full-band asset mismatch: '+ident+' '+band)
                entry['bands']['native_'+band]=native['sha256']
            if ident not in snap:
                raise ValueError('Run tools/retrieve_cover.py for '+ident)
            base,item=snap[ident]
            raster=base/item['raster']
            xml=item['angle_source']
            if sha(raster)!=item['raster_sha256'] or sha(base/xml['file'])!=xml['sha256']:
                raise ValueError('Invalid SNAP files '+ident)
            entry.update(raster_sha256=item['raster_sha256'],model=item['model'])
            entry['bands']['angles']=xml['sha256']
            def stat(v):
                return dict(n=v['paired_pixels'],mean=v['official_fcover_mean_pct'])
            values=stat(item['extent'])
            entry['zones']={k:stat(v) for k,v in item['zones'].items() if v}
            if values['n'] and WINDOW[0]<=day[5:]<=WINDOW[1]:
                days=inputs[day[:4]]
                if day not in days or days[day][0]<values['n']:
                    days[day]=(values['n'],raster,entry)
        else:
            values,entry['zones']=hls(scene,path.parent,masks,zones)
        entry.update(status='reused' if ident in old else 'downloaded',valid=values['n'],mean=values['mean'])
        if not values['n']:
            entry['reason']='已下载，质控后无有效像元'
        if len(records)%100==0:
            print(len(records),ident,flush=True)
    save(BASE/'passes.json',records)
    with (BASE/'passes.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['来源','过境 UTC','产品编号','版本或处理基线','状态','缺失或无效原因','有效像元','均值 S2盖度% 或 HLS NDVI','对应重处理或分片编号','输入 SHA256','结果 SHA256'])
        for r in records:
            writer.writerow([r['source'],r['utc'],r['id'],r['version'],r['status'],r['reason'],r['valid'],r.get('mean'),
                             '|'.join(r['alternate']),'|'.join(k+'='+v for k,v in r['bands'].items()),r.get('raster_sha256')])
    return records,inputs


def composite(archive, year, days):
    raw=[]
    for day,(_,path,_) in sorted(days.items()):
        with rasterio.open(path) as src:
            if any(src.profile[k]!=archive.profile[k] for k in ('width','height','transform','crs')):
                raise ValueError('SNAP grid differs '+day)
            raw.append(src.read((1,2),masked=True).astype('float32').filled(np.nan))
    if raw:
        count=np.isfinite([a[0] for a in raw]).sum(axis=0)
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore',message='All-NaN slice encountered')
            median=np.nanmedian(np.stack(raw),axis=0)
        median[:,count<2]=np.nan
    else:
        count=np.zeros(archive.shape)
        median=np.full((2,*archive.shape),np.nan)
    target=BASE/('summer_'+year+'.tif')
    profile=archive.profile.copy()
    profile.update(dtype='float32',count=3,nodata=-9999,compress='deflate',predictor=3)
    with rasterio.open(target,'w',**profile) as out:
        for i,(values,name) in enumerate(zip([*median,count],['FCOVER median (%)','NDVI FVC median (%)','Valid dates']),1):
            out.write(np.where(np.isfinite(values),values,-9999).astype('float32'),i)
            out.set_band_description(i,name)
        out.update_tags(dates=','.join(sorted(days)),min_dates='2')
    return median[0],dict(file=target.name,sha256=sha(target),dates=sorted(days),inputs=[
        {k:r[k] for k in ('id','utc','raster_sha256')} for d,(_,p,r) in sorted(days.items())])


def run():
    cat=read(BASE/'catalogue.json')
    records,inputs=inventory(cat)
    archive=Archive(ROOT)
    masks={k:v for k,v in zone_masks(archive.features,archive.profile) if v is not None}
    output=dict(start=cat['start'],end=cat['end'],bbox=cat['bbox'],window=WINDOW,sources={},years={},zones={},
                products=references(),ledger_sha256=sha(BASE/'passes.json'),catalogue_sha256=sha(BASE/'catalogue.json'),
                snap_commit=read(STUDY/'fcover/source_manifest.json')['snap_commit'])
    def counts(rows):
        return dict(products=sum(1+len(r['alternate']) for r in rows),passes=len(rows),
                    downloaded=sum(r['status']!='missing' for r in rows),
                    reused=sum(r['status']=='reused' for r in rows),
                    usable=sum((r['valid'] or 0)>0 for r in rows),
                    missing=sum(r['status']=='missing' for r in rows))
    output['annual_counts']={}
    for source in SOURCES:
        rows=[r for r in records if r['source']==source]
        output['sources'][source]=counts(rows)
        for year in range(int(cat['start'][:4]),int(cat['end'][:4])+1):
            y=str(year)
            output['annual_counts'].setdefault(y,{})[source]=counts([r for r in rows if r['utc'][:4]==y])
    layers={}
    for year in output['annual_counts']:
        layers[year],output['years'][year]=composite(archive,year,inputs[year])
    for zone,mask in masks.items():
        annual=[]
        for year,layer in layers.items():
            item=dict(year=year,snap=distribution(layer[mask & np.isfinite(layer)]),
                      ha=archive.area(mask & np.isfinite(layer)),hls={})
            for source in SOURCES:
                rows=[r for r in records if r['source']==source and r['utc'].startswith(year)
                      and WINDOW[0]<=r['utc'][5:10]<=WINDOW[1] and r['zones'].get(zone,{}).get('n',0)>0]
                if source=='s2':
                    item['days']=len(rows)
                else:
                    means=[r['zones'][zone]['mean'] for r in rows]
                    item['hls'][source]=dict(n=len(rows),ndvi=round(float(np.median(means)),4) if means else None)
            annual.append(item)
        a,b=layers['2021'],layers['2025']
        output['zones'][zone]=dict(annual=annual,comparison=change_summary(archive,a,b,np.isfinite(a)&np.isfinite(b),mask))
    # All dashboards use these same ledger rows. Never add S30 to S2 pass counts.
    scenes=[dict(scene_id=r['asset_id'],item_id=r['id'],collection='s2',source=r['catalog'],
                 date=r['utc'][:10],acquired_at=r['utc'],usable=bool(r['valid']),valid_fraction=None)
            for r in records if r['source']=='s2' and r['status']!='missing']
    save(BASE/'scene_index.json',dict(scenes=scenes,ledger_sha256=output['ledger_sha256']))
    save(BASE/'assessment.json',output)
    print(output['sources'],flush=True)


if __name__=='__main__':
    run()
