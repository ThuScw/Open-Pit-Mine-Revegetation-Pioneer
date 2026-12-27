"""Precompute the shipped northwest restoration example on the current optical inventory."""
from concurrent.futures import ProcessPoolExecutor
from collections import defaultdict
from contextlib import closing
import json
import sqlite3
from tools.catalogue import ROOT, read, save
from green_workbench import series_key, flatten_observation
from greening_pixels import plot_series


def year_rows(task):
    plot, files = task
    return plot_series(ROOT, plot, files)


def refresh_example_observations(reference):
    """Refresh the shipped derived JSON only. Never modify a field database."""
    source = [row for row in read(ROOT/'data/recent_observations.json') if row['cell_id']==reference['id']]
    if len(source) != len(read(ROOT/'data/coverage/optical_index.json')):
        raise ValueError('Publish plot series before refreshing the example')
    for name in ('state_demo','state_presentation'):
        directory = ROOT/name
        db = directory/'ecology.sqlite3'
        if not db.is_file():
            continue
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as conn:
            for key,version,body in conn.execute('SELECT id,version,body FROM plots'):
                plot = json.loads(body)
                if (plot.get('kind')!='restoration' or plot.get('geometry')!=reference['geometry']
                        or plot.get('exclusions') or plot.get('calibration')):
                    continue
                path = directory/f'observations_{key}.json'
                if path.parent != directory or not path.is_file():
                    continue
                old = read(path)
                if old.get('boundary_version')!=version or 'pixel_archive' in old:
                    continue
                rows=[dict(r,cell_id=key,boundary_version=version,source_resolution_m=10,
                           quality_threshold=.8) for r in source]
                save(path, dict(boundary_version=version,observations=rows))
                print(name,key,len(rows))


def main():
    from server import App
    app = App(state=ROOT/'.work/publish/state')
    # This example shares G1's outline, with a 70% target. Recompute target area
    # from the pixels instead of copying the reference plot's unthresholded mean.
    plot = dict(app.plot('G1'), target_fvc=.7, kind='restoration')
    inventory = app.green.inventory(plot)
    lookup = {s['scene_id']:s for s,_ in inventory}
    years = defaultdict(list)
    for scene,path in inventory:
        years[scene['acquired_at'][:4]].append(path)
    rows = []
    with ProcessPoolExecutor(3) as pool:
        for items in pool.map(year_rows, [(plot,paths) for paths in years.values()]):
            rows.extend(flatten_observation(r,lookup[r['scene_id']],lookup) for r in items)
            print('Example',len(rows),flush=True)
    name = series_key(app.green.algorithm_hash, plot, inventory)+'.json'
    save(ROOT/'data/validated_series'/name, rows)
    refresh_example_observations(app.plot('G1'))


if __name__=='__main__':
    main()
