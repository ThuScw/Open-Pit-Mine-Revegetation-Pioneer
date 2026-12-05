"""Fetch public terrain and an observed true-colour texture for the mine view."""
from pathlib import Path
import sys,json,hashlib,datetime,math
HERE=Path(__file__).resolve().parent;DEPS=next((p for p in HERE.parents if (p/'tmp/mineguard_case_deps').exists()), HERE.parent)/'tmp/mineguard_case_deps'
if DEPS.exists():sys.path.insert(0,str(DEPS))
import rasterio,numpy as np
from rasterio.windows import from_bounds,Window
from rasterio.warp import transform_bounds,reproject,Resampling
from PIL import Image
from http_range import HTTPRangeFile
DATA=HERE/'data/terrain';WEB=HERE/'web/assets';DATA.mkdir(parents=True,exist_ok=True);WEB.mkdir(exist_ok=True)
reference=HERE/'data/raw/crops/S2B_51TWG_20250711_1_L2A.tif'
with rasterio.open(reference) as ds:bounds=ds.bounds;tr=ds.transform;shape=(ds.height,ds.width);crs=ds.crs
tile='Copernicus_DSM_COG_10_N41_00_E123_00_DEM'
url=f'https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com/{tile}/{tile}.tif'
def open_remote(href):
    def opener(path,mode='rb'):
        if path!='source.tif':raise FileNotFoundError(path)
        return HTTPRangeFile(href)
    return rasterio.open('source.tif',opener=opener)
dem_path=DATA/'mine_dsm_20m.tif'
if not dem_path.exists():
    print('downloading DSM window',flush=True)
    with open_remote(url) as ds:
        box=transform_bounds(crs,ds.crs,*bounds);wf=from_bounds(*box,ds.transform)
        w=Window(math.floor(wf.col_off)-1,math.floor(wf.row_off)-1,math.ceil(wf.width)+3,math.ceil(wf.height)+3)
        source=ds.read(1,window=w);src_tr=ds.window_transform(w);source_crs=ds.crs;nodata=ds.nodata
    dem=np.full(shape,np.nan,dtype='float32')
    reproject(source,dem,src_transform=src_tr,src_crs=source_crs,src_nodata=nodata,dst_transform=tr,dst_crs=crs,dst_nodata=np.nan,resampling=Resampling.bilinear)
    assert np.isfinite(dem).all(),'DSM contains uncovered pixels'
    with rasterio.open(dem_path,'w',driver='GTiff',height=shape[0],width=shape[1],count=1,dtype='float32',crs=crs,transform=tr,compress='deflate') as dst:dst.write(dem,1)
with rasterio.open(dem_path) as ds:dem=ds.read(1)
items=json.loads((HERE/'data/raw/selected_items.json').read_text(encoding='utf-8'));item=next(x for x in items if x['id']=='S2B_51TWG_20250711_1_L2A');texture_url=item['assets']['visual']['href']
texture=WEB/'mine_truecolour.png'
if not texture.exists():
    print('downloading observed true-colour texture',flush=True)
    with open_remote(texture_url) as ds:
        w=from_bounds(*bounds,ds.transform);rgb=ds.read(window=w,out_shape=(3,shape[0]*2,shape[1]*2),resampling=Resampling.bilinear)
    Image.fromarray(np.moveaxis(rgb,0,-1).astype('uint8')).save(texture)
small=dem[::2,::2]
mesh={'width':small.shape[1],'height':small.shape[0],'elevations_m':np.round(small,2).flatten().tolist(),'bounds_utm':list(bounds),'crs':'EPSG:32651','native_resolution_m':30,'mesh_step_m':40,'min_elevation_m':float(dem.min()),'max_elevation_m':float(dem.max()),'texture':'/assets/mine_truecolour.png','dsm_release':2021,'texture_date':'2025-07-11','vertical_datum':'EGM2008 geoid height','source':url}
(WEB/'terrain.json').write_text(json.dumps(mesh,separators=(',',':')),encoding='utf-8')
provenance={'retrieved_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'dsm_source':url,'dsm_documentation':'https://registry.opendata.aws/copernicus-dem/','dsm_release':2021,'surface_type':'DSM including terrain, buildings and vegetation','texture_source':texture_url,'texture_scene':item['id'],'texture_date':item['properties']['datetime'],'derivative_sha256':hashlib.sha256(dem_path.read_bytes()).hexdigest(),'texture_sha256':hashlib.sha256(texture.read_bytes()).hexdigest(),'processing':'DSM bilinear reprojection to optical grid; every second pixel used for terrain mesh'}
(DATA/'provenance.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
print('terrain ready',small.shape,'elevation',dem.min(),dem.max(),flush=True)
