"""Independent summer greenness check; no files here are read by the classifier."""
import sys
import warnings
from pathlib import Path
import numpy as np
import rasterio
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.build_radar import ROOT, DEST, average, digest, read, save


def main():
    base=ROOT/'data/coverage'
    records=read(base/'passes.json')
    with rasterio.open(ROOT/'data/remote23/clcd2025.tif') as template:
        profile=template.profile
    scenes=[]
    planes=[]
    for row in records:
        if row['source']!='hls-l30' or not '2025-06-01'<=row['utc'][:10]<='2025-08-31':
            continue
        scenes.append({k:row[k] for k in ('id','utc','status','bands')})
        if row['status']=='missing':
            continue
        bands=[]
        for band in ('B04','B05','Fmask'):
            path=base/'native'/row['id']/(band+'.tif')
            if digest(path)!=row['bands'][band]:
                raise ValueError(f'HLS checksum mismatch: {path.name}')
            with rasterio.open(path) as ds:
                if bands and any(ds.profile[k]!=src[k] for k in ('width','height','crs','transform')):
                    raise ValueError('HLS band grids differ')
                src=ds.profile
                bands.append(ds.read(1).astype('int32'))
        red,nir,qa=bands
        good=((qa & 63)==0)&((qa>>6)!=3)&(red>=0)&(nir>=0)&(red+nir>100)
        if not good.any():
            continue
        ndvi=np.divide(nir-red,nir+red,out=np.full(red.shape,np.nan),where=good)
        values=average(ndvi,src,profile)
        values[~(average(good,src,profile)>=.8)]=np.nan
        planes.append(values)
    n=np.isfinite(planes).sum(axis=0)
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore',message='All-NaN slice encountered')
        median=np.nanmedian(planes,axis=0)
    path=DEST/'summer_l30_check.npz'
    np.savez_compressed(path,n=n.astype('uint8'),ndvi=median)
    save(DEST/'summer_l30_check.json',dict(scenes=scenes,inventory=digest(base/'passes.json'),
         sha256=digest(path),grid=list(profile['transform'])[:6],crs=profile['crs'].to_wkt()))


if __name__=='__main__':
    main()
