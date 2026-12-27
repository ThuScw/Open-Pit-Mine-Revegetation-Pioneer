"""Reproducible offline preprocessing. Each overpass is read once per calculation grid."""
import hashlib
import json
import os
import argparse
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from tools.catalogue import ROOT, BASE, BOX, read, save
import greening_pixels as green
import xilutian_assess as zones

WORK = ROOT/'.work/history'
GRID = WORK/'grids'
PLOTS = WORK/'plots'
HASH = hashlib.sha256(json.dumps(list(BOX),separators=(',',':')).encode('ascii')).hexdigest()[:16]
SIGNATURE = hashlib.sha256(b''.join((ROOT/p).read_bytes() for p in
    ['greening_pixels.py','tools/campaign_grid.py','data/research_cells.geojson'])).hexdigest()


def scene_rows():
    return [r for r in read(BASE/'catalogue.json')['passes'] if r['source']=='s2']


def full_path(row):
    return ROOT/'data/imported'/(row['id']+'--'+HASH)/'scene.json'


def setup():
    global study_grids, plots
    reference = next(p for p in (ROOT/'data/imported').glob('S2*/scene.json') if p.parent.name.endswith('--'+HASH))
    sample = green._scene(ROOT, reference)
    boundaries = read(ROOT/'data/xilutian21/design_zones.geojson')['features']
    active = [{**row,'geometry':row['properties']['analysis_geometry']} for row in boundaries if row['properties'].get('eligible')]
    study_grids,_ = zones.observation_grids(active, sample.primary_band)
    plots = []
    for feature in read(ROOT/'data/research_cells.geojson')['features']:
        plot = dict(id=feature['properties']['cell_id'],geometry=feature['geometry'],version=1,target_fvc=None)
        params,thresholds=green._settings(plot,None)
        cache={}
        main=green._grid(plot['geometry'],sample.primary_band,cache)
        options=green._optional_grids([sample],plot['geometry'],cache)
        plots.append((plot,params,thresholds,main,options))


def all_plots(scene):
    # All six grids have the exact native pixel origin. Warp the common extent
    # once, then apply each boundary's original fractional weights and masks.
    def full(b):
        return green.Grid(b.crs,b.affine,b.shape,None,None)
    fine, coarse = full(scene.primary_band),full(scene.quality_band)
    maps,valid,land,water,reasons=green._arrays(scene,fine,{'ndre':coarse,'bsi':coarse},plots[0][1])
    rows=[]
    for plot,params,thresholds,main,options in plots:
        if params!=plots[0][1]:
            raise ValueError('Plot-specific calibration requires separate runs')
        def subset(array,src,dst):
            row,col=zones.grid_window(dst,src)
            if (src.crs!=dst.crs or dst.affine!=src.affine*green.Affine.translation(col.start,row.start)
                    or array[row,col].shape!=dst.shape):
                raise ValueError('Plot not aligned with native grid')
            return array[row,col]
        clipped={k:(options.get(k,main),subset(v,g,options.get(k,main))) for k,(g,v) in maps.items()}
        masks=[subset(a,fine,main)for a in (valid,land,water,reasons)]
        item=green._describe(scene,plot,main,clipped,*masks,params,thresholds)
        item['provenance']['same_pass_candidates']=[scene.id]
        rows.append(item)
    return rows


def prepare(path):
    meta=read(path)
    out=PLOTS/(meta['asset_item_id']+'.json')
    scene=green._scene(ROOT,path)
    if not out.exists() or read(out)['signature']!=SIGNATURE or read(out)['sha']!=scene.crop_sha256:
        rows=all_plots(scene)
        save(out,dict(signature=SIGNATURE,sha=scene.crop_sha256,rows=rows))
    zones.cached_scene_arrays(scene,study_grids,GRID)
    return path.parent.name


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers', type=int,default=2)
    args=parser.parse_args()
    PLOTS.mkdir(exist_ok=True,parents=True)
    GRID.mkdir(exist_ok=True,parents=True)
    paths=[full_path(row) for row in scene_rows()]
    ready=[p for p in paths if p.is_file()]
    print(len(ready),'of',len(paths),'published',flush=True)
    import time
    pending = [p for p in paths if p not in ready]
    with ProcessPoolExecutor(args.workers,initializer=setup) as pool:
        for i,_ in enumerate(pool.map(prepare,ready),1):
            if i%50==0:
                print('prepared',i,flush=True)
        for _ in range(90):
            if not pending:
                break
            extra = [p for p in pending if p.is_file()]
            if not extra:
                time.sleep(5)
                continue
            list(pool.map(prepare,extra))
            ready.extend(extra)
            pending = [p for p in pending if p not in extra]
            print('prepared',len(ready),flush=True)
    if len(ready)!=len(paths):
        raise RuntimeError('Finish publishing all scenes before the final run')


if __name__=='__main__':
    main()
