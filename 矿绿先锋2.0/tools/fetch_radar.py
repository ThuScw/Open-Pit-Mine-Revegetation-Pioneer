"""Acquire Sentinel-1 RTC VV/VH, descending relative orbit 105 over the mine."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collections import Counter
import sys
import time
import re
import json
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.catalogue import BASE, BOX, save, read, sat
from tools.cog_tiles import Pool, Tiles

OUT = BASE / "native" / "radar"
HOST = 'sentinel1euwestrtc.blob.core.windows.net'
POOL = Pool()


def get_json(url):
    for i in range(4):
        try:
            with POOL.open(url) as response:
                return json.load(response)
        except (OSError, ValueError):
            if i == 3:
                raise
            time.sleep(i + 1)


def index():
    rows = []
    for year in (2021, 2025):
        url = (f"{sat.PLANETARY}/stac/v1/search?collections=sentinel-1-rtc&bbox=" +
               ','.join(map(str, BOX)) +
               f"&datetime={year}-03-01T00:00:00Z/{year}-11-30T23:59:59Z&limit=160")
        page = get_json(url)
        if any(link['rel']=='next' for link in page['links']):
            raise ValueError('Search truncated')
        for f in page['features']:
            p = f['properties']
            if p['sat:relative_orbit'] != 105 or p['sat:orbit_state'] != 'descending':
                continue
            if not re.fullmatch(r'S1[ABC]_IW_GRDH_1SDV_[0-9A-F_T]+_rtc',f['id']):
                raise ValueError('Unexpected Sentinel-1 item ID')
            row = dict(id=f['id'], orbit=p['sat:relative_orbit'], date=p['datetime'][:10],
                       assets={b:f['assets'][b]['href'].split('?')[0] for b in ('vv','vh')})
            rows.append(row)
        print(year, Counter(r['orbit'] for r in rows if r['date'].startswith(str(year))),flush=True)
    save(OUT/'track105.json', sorted(rows,key=lambda r:r['id']))


def crop(job):
    row, band, token = job
    url = row['assets'][band]
    path = sat._checked_url(url, {HOST}).path
    if not path.startswith('/sentinel1-grd-rtc/GRD/') or not path.endswith('/iw-'+band+'.rtc.tiff'):
        raise ValueError('Unexpected radar path')
    target = OUT/(row['id']+'_'+band+'.tif')
    if target.exists():
        with rasterio.open(target) as src:
            if src.tags().get('source') == url:
                return
    for i in range(4):
        try:
            reader = Tiles(url+'?'+token)
            with reader.dataset(BOX,10) as src:
                window = from_bounds(*transform_bounds('EPSG:4326',src.crs,*BOX),
                                     src.transform).round_offsets().round_lengths()
                a = src.read(1,window=window,masked=True).astype('float32').filled(np.nan)
                profile = dict(driver='GTiff',crs=src.crs, transform=src.window_transform(window),
                               width=a.shape[1],height=a.shape[0],dtype='float32',count=1,
                               nodata=np.nan, compress='deflate',predictor=3)
                if (src.crs.to_epsg()!=32651 or src.res!=(10.,10.) or
                    a.shape!=(window.height,window.width)):
                    raise ValueError(f'Unexpected {src.crs}, {src.res}, {a.shape}, {window}, {np.isfinite(a).mean()}')
            tmp = target.with_suffix('.part.tif')
            with rasterio.open(tmp,'w',**profile) as dest:
                dest.write(a,1)
                dest.update_tags(source=url, item=row['id'], orbit=row['orbit'])
            tmp.replace(target)
            print(target.name, round(np.isfinite(a).mean(),3),flush=True)
            return
        except Exception as e:
            if isinstance(e,ValueError) or i==3:
                print(row['date'],band,type(e).__name__,str(e).split('?')[0][:100],flush=True)
                raise
            time.sleep(i+1)


if __name__=='__main__':
    OUT.mkdir(exist_ok=True, parents=True)
    sat._OPENER=POOL
    if not (OUT/'track105.json').exists() or '--index' in sys.argv:
        index()
    rows = read(OUT/'track105.json')
    if {r['orbit'] for r in rows}!={105} or len({r['id'] for r in rows})!=len(rows):
        raise ValueError('Require unique descending orbit 105 scenes')
    token=get_json(sat.PLANETARY+'/sas/v1/token/sentinel-1-rtc')['token']
    if not re.fullmatch(r'[a-zA-Z0-9%&=._~+:/@-]{20,8192}',token):
        raise ValueError('Invalid public access signature')
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(crop,[(row,b,token) for row in rows for b in ('vv','vh')]))
