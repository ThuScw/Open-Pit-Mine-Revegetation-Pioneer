"""Publish full-band Sentinel-2 crops and reference plot observations for the entire campaign."""
import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from tools.download_study import BASE, BOX, ROOT, STORE, key, read, save, sat
from tools.catalogue import END


def publish(row):
    bounds = list(BOX)
    digest = hashlib.sha256(json.dumps(bounds, separators=(',', ':')).encode('ascii')).hexdigest()[:16]
    name = row['id'] + '--' + digest
    destination = ROOT/'data/imported'/name
    if destination.exists():
        sat._read_inventory(ROOT, destination/'scene.json', verify=True)
        return
    source = STORE/key(row)
    bands = {band: read(source/(band+'.json')) for band in sat.S2_BANDS}
    selected = {k:v for k,v in row.items() if k not in ('xml','alternate_products')}
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.stage-') as stage:
        temp = Path(stage)/name
        temp.mkdir()
        for band, meta in bands.items():
            if meta['file'] != band+'.tif' or meta['href'] != row['assets'][band]['href']:
                raise ValueError((name, band))
            shutil.copyfile(source/meta['file'], temp/meta['file'])
        sat._write_import(temp, selected, 's2', row['id'], name, bounds, bands)
        sat._read_inventory(ROOT, temp/'scene.json', verify=True)
        temp.rename(destination)


def publish_index():
    from tools.campaign_grid import scene_rows, full_path
    from green_workbench import inventory_record
    index=[]
    for row in scene_rows():
        path=full_path(row)
        meta=read(path)
        if meta['item_id']!=row['id'] or set(meta['bands'])!=set(sat.S2_BANDS):
            raise ValueError(path)
        index.append(inventory_record(meta))
    save(BASE/'optical_index.json',sorted(index,key=lambda s:s['acquired_at']))


def series():
    from tools.campaign_grid import PLOTS, SIGNATURE
    from green_workbench import series_key, flatten_observation
    import greening_pixels as green
    from server import App
    app=App(state=ROOT/'.work/publish/state')
    index=read(BASE/'optical_index.json')
    by_plot={}
    for scene in index:
        source=read(PLOTS/(scene['asset_id']+'.json'))
        if source['signature']!=SIGNATURE:
            raise ValueError('Rerun tools.campaign_grid first')
        for row in source['rows']:
            if row['scene_id']!=scene['scene_id'] or row['crop_sha256']!=source['sha']:
                raise ValueError('Source mismatch')
            by_plot.setdefault(row['cell_id'],[]).append(row)
    results=[]
    for plot in app.plots():
        if plot['kind']!='reference':
            continue
        raw=by_plot[plot['id']]
        inventory=app.green.inventory(plot)
        by_id={s['scene_id']:s for s,_ in inventory}
        # Additional local crops or HLS passes may overlap a study pass. Use
        # the normal mosaic/selection routine on those dates for the workbench.
        canonical={s['scene_id'] for s in index}
        extra_days={s['acquired_at'][:10] for s,_ in inventory if s['scene_id'] not in canonical}
        selected=[r for r in raw if r['date'] not in extra_days]
        if extra_days:
            selected+=green.plot_series(ROOT,plot,[p for s,p in inventory if s['acquired_at'][:10] in extra_days])
        rows=[flatten_observation(r,by_id[r['scene_id']],by_id) for r in sorted(selected,key=lambda r:r['acquired_utc'])]
        name=series_key(app.green.algorithm_hash,plot,inventory)+'.json'
        save(ROOT/'data/validated_series'/name,rows)
        results.extend({k:r[k] for k in ('scene_id','date','cell_id','valid_fraction','land_valid_fraction',
                     'ndvi','water_ha','crop_sha256','processing_version','water_method')} for r in raw)
        print(plot['id'],len(raw),len(rows),flush=True)
    save(ROOT/'data/recent_observations.json',results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--series', action='store_true')
    parser.add_argument('--index', action='store_true')
    args=parser.parse_args()
    if args.series:
        series()
    elif args.index:
        publish_index()
    else:
        for row in read(BASE/'catalogue.json')['passes']:
            if row['source']=='s2':
                publish(row)
        publish_index()
        print('Verified imports',len(sat.list_imported(ROOT)))
