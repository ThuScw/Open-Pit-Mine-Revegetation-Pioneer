"""Build reusable 30 m feature planes. Class values from the optical audits never enter."""
from collections import defaultdict
from datetime import date
from pathlib import Path
import hashlib
import sys
import warnings

import numpy as np
import rasterio
from scipy.ndimage import uniform_filter, distance_transform_edt
from rasterio.warp import reproject, Resampling, transform_geom
from rasterio.features import geometry_mask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.catalogue import ROOT, read, save
from tools.fetch_radar import OUT
from xilutian_assess import WC_GROUPS

DEST = ROOT / 'data/remote23/phenology'
STUDY = ROOT / 'data/xilutian21'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pair_days(days):
    # Both years are non-leap. A calendar date is used at most once.
    candidates = []
    for target in sorted(d for d in days if d.startswith('2025-')):
        for base in sorted(d for d in days if d.startswith('2021-')):
            gap = abs((date.fromisoformat(target).replace(year=2021)-date.fromisoformat(base)).days)
            if gap <= 6:
                candidates.append((gap, base, target))
    used, pairs = set(), []
    for gap, base, target in sorted(candidates):
        if base not in used and target not in used:
            pairs.append([base,target,gap])
            used.update([base,target])
    return sorted(pairs)


def average(v, source, dest):
    return reproject(v.astype('float32'), np.full((dest['height'],dest['width']),np.nan,'float32'),
                     src_transform=source['transform'], src_crs=source['crs'], src_nodata=np.nan,
                     dst_transform=dest['transform'], dst_crs=dest['crs'], dst_nodata=np.nan,
                     resampling=Resampling.average)[0]


def mosaic(rows, dest):
    # Adjacent slices can share a timestamp/footprint. Combine on the 10 m grid first.
    parts, base = [], None
    for row in rows:
        pols = []
        for b in ('vv','vh'):
            path = OUT/(row['id']+'_'+b+'.tif')
            with rasterio.open(path) as ds:
                if ds.tags()['source'] != row['assets'][b] or ds.tags()['orbit']!='105':
                    raise ValueError(f'Unexpected RTC provenance {path.name}')
                if base is None:
                    base = ds.profile
                if any(base[k]!=ds.profile[k] for k in ('width','height','crs','transform')):
                    raise ValueError('Unaligned VV/VH or slice')
                a = ds.read(1,masked=True).filled(np.nan)
                pols.append(np.where(a>0,a,np.nan))
        parts.append(pols)
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore',message='Mean of empty slice')
        vv,vh = np.nanmean(parts,axis=0)
    good = np.isfinite(vv)&np.isfinite(vh)
    coverage = average(good,base,dest)
    # Require the full 30 m pixel inside the RTC dataset even at the crop edge.
    inside = np.pad(np.ones((good.shape[0]-8,good.shape[1]-8)),4)
    keep = (coverage>=.8)&(average(inside,base,dest)>=.999)
    values = np.stack([average(np.where(good,a,np.nan),base,dest) for a in (vv,vh)])
    values[:,~keep] = np.nan
    return 10*np.log10(values)


def features(stack, months):
    # Work in dB after averaging linear backscatter within each 30 m cell.
    x = np.concatenate([stack,stack[:,1:2]-stack[:,:1]], axis=1)
    count = np.isfinite(x[:,0]).sum(axis=0)
    ok = count>=np.ceil(.8*len(months))
    result = {}
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore',message='All-NaN slice encountered')
        for name,v in zip(('vv','vh','ratio'), x.transpose(1,0,2,3)):
            p25,mid,p75=np.nanpercentile(v,[25,50,75],axis=0)
            result[name]=mid
            result[name+'_iqr']=p75-p25
            for season,selected in [('spring',months<5),('green',(months>=5)&(months<9)),('fall',months>=9)]:
                ok &= np.isfinite(v[selected]).sum(axis=0)>=2
                result[name+'_'+season]=np.nanmedian(v[selected],axis=0)
            for size in (3,5):
                support = uniform_filter(np.isfinite(mid).astype(float),size)
                def local(a):
                    return uniform_filter(np.nan_to_num(a),size)/np.maximum(support,.001)
                mu=local(mid)
                result[name+'_mean'+str(size)] = mu
                result[name+'_sd'+str(size)] = np.sqrt(np.maximum(0,local(mid**2)-mu**2))
                ok &= support>=.8
    planes = np.stack(list(result.values()),axis=-1).astype('float32')
    planes[~ok]=np.nan
    return list(result),planes,count.astype('uint8')


def main():
    # Template for row and column addressing only. No CLCD values read.
    with rasterio.open(ROOT/'data/remote23/clcd2025.tif') as template:
        profile=template.profile
        shape=template.shape
    zones=read(STUDY/'design_zones.geojson')['features']
    south=next(f['geometry'] for f in zones if f['properties']['id']=='south-w500-e3000')
    area=geometry_mask([transform_geom('EPSG:4326',profile['crs'],south)],out_shape=shape,
                       transform=profile['transform'],all_touched=True,invert=True)
    distance=distance_transform_edt(~area)*30
    external=distance>400
    with rasterio.open(STUDY/'worldcover2021.tif') as wc:
        codes=wc.read(1,masked=True).filled(0)
        props=np.stack([average(np.isin(codes,group),wc.profile,profile) for group in WC_GROUPS.values()])
        labels=np.where(external & (props.max(axis=0)>=.75),props.argmax(axis=0)+1,0).astype('uint8')
    # Keep evidence of every granule, including unpaired dates.
    rows=read(OUT/'track105.json')
    days=defaultdict(list)
    for row in rows:
        if row['orbit']!=105 or not row['id'].startswith(('S1A_', 'S1B_', 'S1C_')):
            raise ValueError('Unexpected platform or relative orbit')
        row['sha256']={b:digest(OUT/(row['id']+'_'+b+'.tif')) for b in ('vv','vh')}
        days[row['date']].append(row)
    pairs=pair_days(days)
    months=np.array([int(p[1][5:7]) for p in pairs])
    if min((months<5).sum(), ((months>=5)&(months<9)).sum(), (months>=9).sum())<2:
        raise ValueError('Insufficient seasonal pairs')
    payload=dict(external=external, labels=labels, area=area)
    for i,year in enumerate(('2021','2025')):
        stack=np.stack([mosaic(days[p[i]],profile) for p in pairs])
        names,planes,n=features(stack,months)
        payload['x'+year]=planes
        payload['n'+year]=n
        print(year,len(days),len(pairs),np.bincount(labels[np.isfinite(planes[:,:,0])]),flush=True)
    path=DEST/'radar_features.npz'
    np.savez_compressed(path,**payload)
    save(DEST/'radar_sources.json',dict(scenes=rows, pairs=pairs,features=names,
         orbit=105,buffer_m=400,grid=list(profile['transform'])[:6],crs=profile['crs'].to_wkt(),
         sha256=digest(path),worldcover=digest(STUDY/'worldcover2021.tif'),
         zones=digest(STUDY/'design_zones.geojson')))


if __name__=='__main__':
    main()
