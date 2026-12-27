"""Render Sentinel-2 L2A reflectance on the same UTM grid as the offline DSM."""
from pathlib import Path
import argparse
import json
import shutil
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from tools.download_study import BASE, BOX, ROOT, STORE, key, read, save, sat
from tools.catalogue import END
from xilutian_fcover import save_preview, FCOVER_COLORS, RECENT_PAIRS, compare_dates

DATA = ROOT/'data'
ASSETS = ROOT/'web/assets'
EXTRA = DATA/'remote23/extra'
FOCUS = '2026-10-19'
PAIRED = {first for _,_,first,_ in RECENT_PAIRS}


def publish_cover(directory):
    path = BASE/'snap'/(directory.name+'.json')
    if not path.exists():
        return  # already in the original 90-scene archive
    scene = read(path)
    raster = path.parent/scene['raster']
    published = EXTRA/(raster.stem+'.json')
    if published.exists() and read(published).get('raster_sha256') == scene['raster_sha256'] and (EXTRA/raster.name).is_file() and sat._sha(EXTRA/raster.name)==scene['raster_sha256']:
        return
    if sat._sha(raster) != scene['raster_sha256']:
        raise ValueError(raster)
    scene['raster'] = raster.name
    shutil.copyfile(raster, EXTRA/raster.name)
    xml = EXTRA/'angles'/(raster.stem+'.xml')
    xml.parent.mkdir(exist_ok=True)
    shutil.copyfile(directory/'angles.xml', xml)
    scene['angle_source']['file'] = xml.relative_to(EXTRA).as_posix()
    if scene['extent']['paired_pixels']:
        with rasterio.open(raster) as ds:
            preview = EXTRA/(raster.stem+'_fcover.png')
            save_preview(preview, ds.read(1, masked=True).filled(np.nan), FCOVER_COLORS)
            scene['fcover_preview'] = preview.name
    save(EXTRA/(raster.stem+'.json'), scene)


def render(row, bounds, duplicate=False):
    directory = STORE/key(row)
    date = row['acquired_utc'][:10]
    rgb = []
    for band in ('B04','B03','B02','SCL'):
        meta = read(directory/(band+'.json'))
        path = directory/meta['file']
        if meta['href'] != row['assets'][band]['href'] or sat._sha(path) != meta['sha256']:
            raise ValueError(path)
        with rasterio.open(path) as ds:
            if ds.crs.to_epsg() != 32651 or rasterio.coords.disjoint_bounds(ds.bounds, bounds):
                raise ValueError(ds.bounds)
            window = from_bounds(*bounds, ds.transform)
            window = window.round_offsets().round_lengths()
            values = ds.read(1,window=window)
            if values.shape != (window.height,window.width):
                raise ValueError((date, band, window))
        if band == 'SCL':
            snow = np.mean(values==11)
            clouds = np.mean(np.isin(values,[3,8,9,10]))
        else:
            rgb.append(values.astype('float32') * meta['scale'] + meta['offset'])
    # Single stretch across RGB bands. Larger reflectance range preserves winter highlights.
    white = .93 if snow>.1 or clouds>.5 else .31
    rgb = np.rint(np.clip(np.stack(rgb)/white,0,1)**.65*255).astype('uint8')
    label = date + ('-'+key(row)[:3] if duplicate else '')
    target = ASSETS/('mine_'+label+'.png')
    with rasterio.open(target,'w',driver='PNG',width=rgb.shape[2],height=rgb.shape[1],count=3,dtype='uint8') as ds:
        ds.write(rgb)
    return dict(date=date, id=label, satellite=key(row)[:3], url='/assets/'+target.name, snow=round(float(snow)*100,1),
                cloud=round(float(clouds)*100,1), white=white, scene=key(row),
                utc=row['acquired_utc'], sha256=sat._sha(target))


def cover_index():
    rows=[]
    for path in sorted(EXTRA.glob('*.json')):
        item=read(path)
        if item['fcover_preview'] and item['extent']['paired_pixels']:
            rows.append({k:item[k] for k in ('scene_id','item_id','acquired_utc','corners_wgs84','fcover_preview','raster','zones')})
    zones=read(DATA/'xilutian21/design_zones.geojson')['features']
    pairs=compare_dates(rows, zones, EXTRA, [(key,a,b) for key,_,a,b in RECENT_PAIRS])
    save(EXTRA.parent/'cover_index.json',dict(observations=rows,time_pairs=pairs))


def fetch_bands():
    from tools.download_study import component, Pool
    from concurrent.futures import ThreadPoolExecutor
    sat._OPENER = Pool()
    with ThreadPoolExecutor(10) as pool:
        jobs=[]
        for row in read(BASE/'catalogue.json')['passes']:
            if row['source'] != 's2':
                continue
            bands = sat.S2_BANDS
            jobs.extend(pool.submit(component, row, band) for band in bands)
        for job in jobs:
            job.result()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch',action='store_true',help='Complete the native RGB and assessment bands')
    if parser.parse_args().fetch:
        fetch_bands()
    terrain = read(ASSETS/'terrain.json')
    provenance = read(DATA/'terrain_provenance.json')
    historical = ASSETS/'mine_2025-07-11.png'
    if not historical.exists() and terrain['texture_date']=='2025-07-11':
        shutil.copyfile(ASSETS/'mine_truecolour.png',historical)
        save(DATA/'terrain_texture_2025.json',provenance)
    from collections import Counter
    rows = [r for r in read(BASE/'catalogue.json')['passes'] if r['source']=='s2']
    duplicates = Counter(r['acquired_utc'][:10] for r in rows)
    images = []
    for i, row in enumerate(rows,1):
        publish_cover(STORE/key(row))
        images.append(render(row,terrain['bounds_utm'],duplicates[row['acquired_utc'][:10]]>1))
        if i%50==0:
            print(i,flush=True)
    if len(set(r['id'] for r in images))!=len(rows):
        raise ValueError('Ambiguous imagery identifier')
    cover_index()
    images.sort(key=lambda r:(r['date'],-r['cloud'],r['utc']),reverse=True)
    default=next(i for i in images if i['date']==FOCUS)
    shutil.copyfile(ASSETS/Path(default['url']).name, ASSETS/'mine_truecolour.png')
    terrain['texture_date']=FOCUS
    save(ASSETS/'terrain.json',terrain)
    provenance.update(texture_date=default['utc'], texture_scene=default['scene'],
                      texture_source=[read(STORE/default['scene']/(band+'.json'))['href']
                                      for band in ('B04','B03','B02')],
                      texture_sha256=default['sha256'],derivative_sha256=sat._sha(ASSETS/'terrain.json'),
                      texture_processing='Sentinel-2 L2A B04/B03/B02, sRGB display stretch (reflectance / white)^0.65')
    save(DATA/'terrain_provenance.json', provenance)
    manifest = read(DATA/'source_manifest.json')
    manifest['files']['terrain_provenance.json']=sat._sha(DATA/'terrain_provenance.json')
    save(DATA/'source_manifest.json',manifest)
    save(DATA/'truecolour.json',dict(bounds_utm=terrain['bounds_utm'],crs='EPSG:32651',pixel_m=10,
                                   gamma_exponent=.65,default=FOCUS,scenes=images))
    public=[{k:r[k] for k in ('id','date','satellite','url','snow','cloud')} for r in images]
    (ROOT/'web/imagery.js').write_text('// Generated by tools.publish_imagery\nexport const mapDate = '+json.dumps(FOCUS)+
            ';\nexport const imagery = '+json.dumps(public,separators=(',',':'))+';\n',encoding='utf8')
    from tools.overview_selection import publish_selection
    publish_selection()
    print(len(images),images[0],default)


if __name__ == '__main__':
    main()
