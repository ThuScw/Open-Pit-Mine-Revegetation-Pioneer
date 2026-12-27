"""Reconstruct SNAP FCOVER for every successfully archived Sentinel-2 overpass."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.download_study import STORE, BASE, ROOT, key, load_old, read, save, sat
from xilutian_fcover import process_scene, Fcover

STUDY = ROOT/'data/xilutian21'
BASELINE = STUDY/'fcover'
OUT = BASE/'snap'


def run():
    zones = read(STUDY/'design_zones.geojson')['features']
    commit = read(BASELINE/'source_manifest.json')['snap_commit']
    models = {name:Fcover(BASELINE/'official_auxdata'/name) for name in ['S2A_10m','S2B_10m','S2C_10m']}
    old = load_old()
    OUT.mkdir(exist_ok=True)
    count = good = 0
    rows = read(BASE/'catalogue.json')['passes']
    for row in rows:
        if row['source']!='s2' or row['id'] in old:
            continue
        folder = STORE/key(row)
        src = folder/'scene.json'
        if not src.is_file():
            continue
        target = OUT/(key(row)+'.json')
        input_hash = sat._sha(src)
        if target.exists():
            prior = read(target)
            if (input_hash == prior['input_sha256'] and prior.get('commit')==commit and
                (OUT/prior['raster']).is_file() and sat._sha(OUT/prior['raster'])==prior['raster_sha256']):
                continue
        scene = read(src)
        angles = {**scene['angles'],'file':'../native/'+key(row)+'/angles.xml'}
        manifest = dict(snap_commit=commit, inputs={row['id']:angles})
        result = process_scene(folder,OUT,manifest,models,zones,previews=False)
        save(target,dict(result,input_sha256=input_hash,commit=commit))
        count += 1
        good += int(result['extent']['paired_pixels']>0)
        if count%20==0:
            print(count,good,key(row),flush=True)
    print('Rebuilt',count,'valid',good)


if __name__=='__main__':
    run()
