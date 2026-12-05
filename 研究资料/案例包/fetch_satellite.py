"""Download public Sentinel-2 COG windows for the documented Fushun research AOI.
No credentials are used. Crops are analysis derivatives, not whole source products.
"""
from pathlib import Path
import os,sys,json,time,hashlib,datetime,concurrent.futures,tempfile,shutil
HERE=Path(__file__).resolve().parent
DEPS=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)/'tmp'/'mineguard_case_deps'
ASCII_DEPS=Path(tempfile.gettempdir())/'mineguard_deps_20261126'
if ASCII_DEPS.exists():DEPS=ASCII_DEPS
if DEPS.exists():sys.path.insert(0,str(DEPS))
os.environ['GDAL_DISABLE_READDIR_ON_OPEN']='EMPTY_DIR'
os.environ['CPL_VSIL_CURL_ALLOWED_EXTENSIONS']='.tif'
os.environ['GDAL_HTTP_TIMEOUT']='35'
os.environ['GDAL_HTTP_MAX_RETRY']='2'
os.environ['GDAL_HTTP_RETRY_DELAY']='1'
os.environ['GDAL_HTTP_MULTIRANGE']='SERIAL'
os.environ['GDAL_HTTP_MERGE_CONSECUTIVE_RANGES']='YES'
import certifi
ca=Path(tempfile.gettempdir())/'mineguard_ca.pem'
shutil.copyfile(certifi.where(),ca)
os.environ['CURL_CA_BUNDLE']=str(ca)
os.environ['GDAL_HTTP_CAINFO']=str(ca)
import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from rasterio.transform import from_origin
from rasterio.enums import Resampling
from http_range import HTTPRangeFile
RAW=HERE/'data'/'raw';CROPS=RAW/'crops';CROPS.mkdir(parents=True,exist_ok=True)
# Research window; no claim of being the legal mine or engineering boundary.
BBOX=[123.84,41.83,123.92,41.86]
bb=transform_bounds('EPSG:4326','EPSG:32651',*BBOX)
x0=np.floor(bb[0]/20)*20;y0=np.floor(bb[1]/20)*20
x1=np.ceil(bb[2]/20)*20;y1=np.ceil(bb[3]/20)*20
transform=from_origin(x0,y1,20,20);width=int((x1-x0)/20);height=int((y1-y0)/20)
items={}
for file in sorted(RAW.glob('s2_*_catalog.json')):
 for f in json.loads(file.read_text(encoding='utf-8'))['features']:
  if f['properties'].get('grid:code')=='MGRS-51TWG':items[f['id']]=f
# Keep all low-cloud scenes in the growing season. Never select on observed change or forecast error.
selected=[f for f in items.values() if 4<=int(f['properties']['datetime'][5:7])<=10]
# One acquisition per date, preferring earliest catalog creation when duplicate processing entries exist.
dates={}
for f in sorted(selected,key=lambda f:f['properties'].get('created','')):
 dates.setdefault(f['properties']['datetime'][:10],f)
selected=sorted(dates.values(),key=lambda f:f['properties']['datetime'])
only_id=sys.argv[sys.argv.index('--only')+1] if '--only' in sys.argv else None
if not only_id and '--sample' not in sys.argv:(RAW/'selected_items.json').write_text(json.dumps(selected,ensure_ascii=False,indent=2),encoding='utf-8')
if '--sample' in sys.argv:selected=[min([f for f in selected if f['properties']['datetime'].startswith('2024')],key=lambda f:f['properties']['eo:cloud_cover'])]
if only_id:selected=[f for f in selected if f['id']==only_id]
print('selected',len(selected),'shape',height,width,flush=True)
def run(f):
 p=CROPS/(f['id']+'.tif');meta=CROPS/(f['id']+'.json')
 if p.exists() and meta.exists() and hashlib.sha256(p.read_bytes()).hexdigest()==json.loads(meta.read_text())['crop_sha256']:return {'id':f['id'],'state':'cached'}
 try:
  arrays=[];sources=[]
  for band in ['red','green','nir','scl']:
   a=f['assets'][band]
   def opener(path,mode='rb'):
    if path!='source.tif':raise FileNotFoundError(path)
    return HTTPRangeFile(a['href'])
   with rasterio.Env(CURL_CA_BUNDLE=str(ca),GDAL_HTTP_CAINFO=str(ca)):
    with rasterio.open('source.tif',opener=opener) as ds:
     w=from_bounds(x0,y0,x1,y1,ds.transform)
     arr=ds.read(1,window=w,out_shape=(height,width),resampling=Resampling.nearest if band=='scl' else Resampling.average)
   arrays.append(arr.astype('uint16'));sources.append({'band':band,'href':a['href'],'raster_metadata':a.get('raster:bands')})
  with rasterio.open(p,'w',driver='GTiff',height=height,width=width,count=4,dtype='uint16',crs='EPSG:32651',transform=transform,compress='deflate') as ds:
   for i,arr in enumerate(arrays,1):ds.write(arr,i);ds.set_band_description(i,['red','green','nir','scl'][i-1])
  info={'item_id':f['id'],'datetime':f['properties']['datetime'],'catalog_created':f['properties'].get('created'),'product_generation_time':f['properties'].get('s2:generation_time'),'boa_offset_applied':f['properties'].get('earthsearch:boa_offset_applied'),'sources':sources,'crop_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'crop_crs':'EPSG:32651','bbox_wgs84':BBOX,'pixel_m':20,'downloaded_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
  meta.write_text(json.dumps(info,indent=2),encoding='utf-8')
  good=float(np.isin(arrays[3],[4,5,6]).mean())
  print(f['id'],'valid',round(good,3),flush=True)
  return {'id':f['id'],'state':'ok','valid':good}
 except Exception as e:
  import traceback
  print('FAILED',f['id'],repr(e),repr(e.__cause__),flush=True);return {'id':f['id'],'state':'failed','error':traceback.format_exc()}
with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:results=list(ex.map(run,selected))
(RAW/('download_retry_log.json' if only_id else 'download_log.json')).write_text(json.dumps(results,indent=2),encoding='utf-8')
print('DONE',len(results),'failed',sum(x['state']=='failed' for x in results),flush=True)
