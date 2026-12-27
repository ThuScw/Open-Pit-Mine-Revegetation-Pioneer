"""Additional within-cell and terrain features. Rebuild only from the orbit-105 archive."""
from collections import defaultdict
from pathlib import Path
import sys
import warnings

import numpy as np
import rasterio
from affine import Affine
from rasterio.warp import reproject, Resampling
from scipy.ndimage import uniform_filter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.build_radar import DEST, ROOT, STUDY, OUT, digest, read, save


def on_grid(v, src, grid, method=Resampling.average):
    return reproject(v.astype('float32'),np.full(grid['shape'],np.nan,'float32'),
                     src_transform=src['transform'],src_crs=src['crs'],src_nodata=np.nan,
                     dst_transform=grid['transform'],dst_crs=grid['crs'],dst_nodata=np.nan,
                     resampling=method)[0]


def time_features(days, grid):
    # Per-date VV and VH share the same valid mask. Merge slice overlap in power units.
    seq=[]
    template=None
    for rows in days:
        slices=[]
        for row in rows:
            bands=[]
            for pol in ('vv','vh'):
                path=OUT/(row['id']+'_'+pol+'.tif')
                if digest(path)!=row['sha256'][pol]:
                    raise ValueError('Unexpected radar crop: '+path.name)
                with rasterio.open(path) as src:
                    if template is None:
                        template=src.profile
                    if any(template[k]!=src.profile[k] for k in ('width','height','transform','crs')):
                        raise ValueError('Radar slices not aligned')
                    a=src.read(1,masked=True).filled(np.nan)
                    bands.append(a)
            x=np.stack(bands)
            x[:,~((x>0)&np.isfinite(x)).all(axis=0)]=np.nan
            slices.append(x)
        seq.append(10*np.log10(np.nanmean(slices,axis=0)))
    stack=np.stack(seq)
    count=np.isfinite(stack[:,0]).sum(axis=0)
    out={}
    for name,x in [('vv',stack[:,0]),('vh',stack[:,1]),('ratio',stack[:,1]-stack[:,0])]:
        # Time-robust texture within each coarse footprint, not the texture of a 30 m mosaic.
        q10,mid,q90=np.nanpercentile(x,[10,50,90],axis=0)
        change=np.nanmedian(np.abs(np.diff(x,axis=0)),axis=0)
        for a in (mid,q10,q90,change):
            a[count<.8*len(seq)]=np.nan
        mu=on_grid(mid,template,grid)
        out[name+'_within_sd']=np.sqrt(np.maximum(0,on_grid(mid*mid,template,grid)-mu*mu))
        out[name+'_p90_p10']=on_grid(q90-q10,template,grid)
        out[name+'_step']=on_grid(change,template,grid)
    return out


def main():
    src=read(DEST/'radar_sources.json')
    if src['sha256']!=digest(DEST/'radar_features.npz'):
        raise ValueError('Rebuild radar_sources.json')
    with np.load(DEST/'radar_features.npz') as a:
        grid=dict(shape=a['labels'].shape,transform=Affine(*src['grid']),crs=src['crs'])
    days=defaultdict(list)
    for row in src['scenes']:
        days[row['date']].append(row)
    data={}
    for i,year in enumerate(('2021','2025')):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',RuntimeWarning)
            out=time_features([days[p[i]] for p in src['pairs']],grid)
        data['detail'+year]=np.stack(list(out.values()),axis=-1)
        print(year,len(out),flush=True)
    dsm=ROOT/'data/remote23/dsm.tif'
    with rasterio.open(dsm) as src_dem:
        h=on_grid(src_dem.read(1,masked=True).astype('float32').filled(np.nan),
                  src_dem.profile, grid,Resampling.bilinear)
    dy,dx=np.gradient(h,30.)
    # No absolute elevation, geographic coordinates or zone identifiers.
    local=uniform_filter(np.nan_to_num(h),size=5)
    data['terrain']=np.stack([dx,dy,np.hypot(dx,dy),h-local],axis=-1)
    target=DEST/'radar_detail.npz'
    np.savez_compressed(target,**data)
    save(DEST/'radar_detail.json',dict(sha256=digest(target),source=src['sha256'],dsm=digest(dsm),
         canopy=digest(STUDY/'canopy_structure.tif'),detail=list(out),
         terrain=['east_gradient','south_gradient','slope_tangent','local_relief']))
    print(target,flush=True)


if __name__=='__main__':
    main()
