"""按导入工程边界重算归档影像指标；保持真实空间支持与来源。"""
from pathlib import Path
import sys,json,argparse,hashlib,os
ROOT=Path(__file__).resolve().parent
import numpy as np
import rasterio
from rasterio.warp import transform_geom
from rasterio.features import geometry_mask
from scipy.ndimage import binary_dilation
from server import App
def run(state=None):
 app=App(state=state);src=ROOT/json.loads((ROOT/'data/source_manifest.json').read_text(encoding='utf-8'))['raw_crops']
 plots=[p for p in app.plots() if p['kind']=='restoration']
 if not plots:print('已更新历史观测区分析。导入工程边界后可计算地块观测。');return
 files=sorted(src.glob('*.tif'))
 if not files:raise ValueError('请连接来源影像目录：'+str(src))
 for plot in plots:
  rows=[]
  for file in files:
   meta=json.loads(file.with_suffix('.json').read_text(encoding='utf-8'))
   if hashlib.sha256(file.read_bytes()).hexdigest()!=meta['crop_sha256']:raise ValueError('影像校验失败：'+file.name)
   with rasterio.open(file) as ds:
    projected=transform_geom('EPSG:4326',ds.crs,plot['geometry'])
    # A straight-edged polygon is fully within this convex raster rectangle
    # exactly when all its vertices are within the rectangle.
    if not all(ds.bounds.left<=x<=ds.bounds.right and ds.bounds.bottom<=y<=ds.bounds.top for x,y in projected['coordinates'][0]):continue
    mask=geometry_mask([projected],out_shape=(ds.height,ds.width),transform=ds.transform,invert=True)
    n=int(mask.sum())
    if not n:continue
    raw=ds.read();refl=[]
    for i,source in enumerate(meta['sources'][:3]):
     rb=source['raster_metadata'][0];refl.append(raw[i].astype(float)*rb.get('scale',.0001)+(0 if meta.get('boa_offset_applied') is True else rb.get('offset',0)))
    red,green,nir=refl;scl=raw[3];bad=binary_dilation(np.isin(scl,[0,1,2,3,7,8,9,10,11]),iterations=1)
    valid=mask&~bad&np.isin(scl,[4,5,6])&np.all(raw[:3]>0,axis=0)&((red+nir)>.01)
    land=valid&np.isin(scl,[4,5]);q=int(land.sum())/n;ndvi=np.divide(nir-red,nir+red,out=np.zeros_like(red),where=valid)
    water=valid&(scl==6);px=abs(ds.transform.a*ds.transform.e)/10000
    rows.append({'scene_id':meta['item_id'],'date':meta['datetime'][:10],'cell_id':plot['id'],'ndvi':float(np.median(ndvi[land])) if q>=.8 else None,'valid_fraction':float(valid.sum()/n),'land_valid_fraction':q,'water_ha':float(water.sum()*px),'source_resolution_m':abs(ds.transform.a),'crop_sha256':meta['crop_sha256'],'processing_version':'ecology-scl-v1','quality_threshold':.8,'water_method':'SCL6'})
  target=app.state/('observations_'+plot['id']+'.json');tmp=target.with_suffix('.tmp')
  tmp.write_text(json.dumps({'boundary_version':plot['version'],'observations':rows},ensure_ascii=False,allow_nan=False),encoding='utf-8');os.replace(tmp,target)
  print(plot['name'],len(rows),'景',sum(r['ndvi'] is not None for r in rows),'次有效观测',('；请补充完整覆盖地块的影像' if not rows else ''))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--state');run(p.parse_args().state)
