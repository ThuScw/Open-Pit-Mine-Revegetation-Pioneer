"""Recompute timestamped plot observations and preserve georeferenced pixel maps."""

import argparse
import gzip
from hashlib import file_digest
from io import TextIOWrapper
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from greening_pixels import PROCESSING_VERSION, QUALITY_LEGEND, plot_series
from server import App


ROOT = Path(__file__).resolve().parent


def _atomic_json(path, data):
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            json.dump(data, temp, ensure_ascii=False, allow_nan=False)
        except BaseException:
            temp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def _save_plot(app, plot, files):
    observation_path = app.state / f'observations_{plot["id"]}.json'
    with NamedTemporaryFile(dir=app.state, delete=False) as temp:
        temp_path = Path(temp.name)
    seen_grids = {}
    try:
        with temp_path.open('wb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as zipped, \
                TextIOWrapper(zipped, encoding='utf-8') as store:
            def write_item(item):
                store.write(json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')

            def store_pixels(row, maps):
                layers = {}
                for index, layer in maps.items():
                    values = layer.pop('values')
                    key = (layer['source_crs'], layer['resolution_m'], *layer['bounds'])
                    if key not in seen_grids:
                        seen_grids[key] = len(seen_grids)
                        write_item({'type': 'grid', 'id': seen_grids[key], **layer})
                    layers[index] = {'grid_id': seen_grids[key], 'values': values}
                write_item({'type': 'observation', 'scene_id': row['scene_id'], 'datetime': row['datetime'],
                            'provenance': row['provenance'], 'layers': layers})

            write_item({'type': 'manifest', 'processing_version': PROCESSING_VERSION,
                        'plot_id': plot['id'], 'boundary_version': plot['version'], 'geometry': plot['geometry'],
                        'exclusions': plot.get('exclusions', []), 'quality_legend': QUALITY_LEGEND})
            observations = plot_series(app.root, plot, files, calibration=plot.get('calibration'), pixel_sink=store_pixels)
        with temp_path.open('rb') as raw:
            digest = file_digest(raw, 'sha256').hexdigest()[:16]
        pixel_path = app.state / f'pixels_{plot["id"]}_v{plot["version"]}_{digest}.jsonl.gz'
        os.replace(temp_path, pixel_path)
    finally:
        temp_path.unlink(missing_ok=True)
    _atomic_json(observation_path, {'boundary_version': plot['version'], 'processing_version': PROCESSING_VERSION,
                                    'pixel_archive': pixel_path.name, 'observations': observations})
    return observations


def run(state=None, plot_id=None):
    app = App(state=state)
    manifest = json.loads((ROOT / 'data/source_manifest.json').read_text(encoding='utf-8'))
    src = ROOT / manifest['raw_crops']
    plots = [app.plot(plot_id)] if plot_id else [p for p in app.plots() if p['kind'] == 'restoration']
    if not plots:
        print('导入工程边界后可计算地块观测，也可用 --plot 选择观测区。')
        return
    files = sorted(src.glob('*.tif')) + sorted((ROOT / 'data/imported').glob('*/scene.json'))
    if not files:
        raise ValueError(f'请连接来源影像目录：{src}')
    for plot in plots:
        rows = _save_plot(app, plot, files)
        print(plot['name'], len(rows), '景', sum(r['ndvi'] is not None for r in rows), '次有效观测')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--state')
    parser.add_argument('--plot')
    args = parser.parse_args()
    run(args.state, args.plot)
