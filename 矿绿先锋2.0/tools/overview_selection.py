"""Choose clear, comparable overview photos. Never filter the scientific time series."""
from datetime import date
import json
import warnings

import numpy as np
import rasterio
from rasterio.errors import NotGeoreferencedWarning
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import transform_geom
from rasterio.windows import from_bounds

from tools.catalogue import ROOT, read

DATA = ROOT / 'data'
WEB = ROOT / 'web'
# Anchor and maximum calendar offset (days) within each quarter.
WINDOWS = (('03-20', 25), ('06-08', 16), ('08-01', 35), ('10-18', 20))
# Add an earlier observation without moving the original Q2 comparison.
MAY_WINDOW = ('05-21', 12)


def regions(manifest):
    west, south, east, north = manifest['bounds_utm']
    transform = from_origin(west, north, 20, 20)
    shape = (round((north-south)/20), round((east-west)/20))
    masks = []
    for file in ('research_cells.geojson', 'xilutian21/design_zones.geojson'):
        for feature in read(DATA/file)['features']:
            geometry = transform_geom('EPSG:4326', manifest['crs'], feature['geometry'])
            region = geometry_mask([geometry], shape, transform, invert=True)
            if region.any():
                masks.append(region)
    return transform, masks


def measure(photo, manifest, transform, masks, mine, pixels):
    path = DATA/'coverage/native'/photo['scene']/'SCL.tif'
    with rasterio.open(path) as ds:
        window = from_bounds(*manifest['bounds_utm'], ds.transform).round_offsets().round_lengths()
        if ds.crs != manifest['crs'] or ds.window_transform(window) != transform:
            raise ValueError(f'Unexpected SCL grid for {path}')
        scl = ds.read(1, window=window)
    # No data, saturated, cloud shadow, cloud, cirrus and snow/ice.
    blocked = np.isin(scl, (0, 1, 3, 8, 9, 10, 11))
    mine_pct = 100 * blocked[mine].mean()
    worst_pct = max(100 * blocked[mask].mean() for mask in masks)
    if mine_pct > 1 or worst_pct > 4 or (scl[mine] == 7).mean() > .20:
        return None

    # Assess the actual, unaltered 10 m PNG shown on the map. SCL alone
    # misses some washed-out images. Never rank scenes by vegetation amount.
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', NotGeoreferencedWarning)
        with rasterio.open(WEB/photo['url'].lstrip('/')) as ds:
            rgb = ds.read().astype('float32')
    gray = rgb.mean(axis=0)
    contrast = float(np.ptp(np.percentile(gray[pixels], [10, 90])))
    detail = float(np.abs(np.diff(gray, axis=1))[pixels[:, 1:] & pixels[:, :-1]].mean())
    if (contrast < 40 or detail < 3.9 or np.percentile(rgb[2][pixels], 10) >= 90
            or (rgb[:, pixels].min(axis=0) > 210).mean() > .004):
        return None
    return dict(id=photo['id'], blockedPct=round(float(mine_pct), 4),
                worstPct=round(float(worst_pct), 4), contrast=round(contrast, 2),
                detail=round(detail, 3))


def select(manifest):
    transform, masks = regions(manifest)
    mine = np.logical_or.reduce(masks)
    pixels = mine.repeat(2, axis=0).repeat(2, axis=1)
    groups = {}
    earlier = {}
    for photo in manifest['scenes']:
        day = date.fromisoformat(photo['date'])
        quarter = (day.month-1)//3
        group = groups.setdefault((day.year, quarter), [])
        windows = [(WINDOWS[quarter], group)]
        if quarter == 1:
            windows.append((MAY_WINDOW, earlier.setdefault(day.year, [])))
        eligible = []
        for (anchor, tolerance), pool in windows:
            gap = abs((day-date.fromisoformat(f'{day.year}-{anchor}')).days)
            if gap <= tolerance:
                eligible.append((gap, pool))
        if not eligible or photo['cloud'] > 2 or photo['snow'] > .5:
            continue
        quality = measure(photo, manifest, transform, masks, mine, pixels)
        if quality is None:
            continue
        if quarter == 1 and (photo['cloud'] > .5 or photo['snow'] or
                             quality['blockedPct'] > .1 or quality['worstPct'] > 1):
            continue
        # Prefer very clear frames. Within a tier, balance calendar distance
        # against local obstruction and low detail. ID breaks ties deterministically.
        penalty = 4*photo['cloud'] + 8*quality['blockedPct'] + 3*max(0, 5-quality['detail'])
        for gap, pool in eligible:
            pool.append(((photo['cloud'] > .5, gap + penalty, photo['id']), day, quality))

    selected, additions = [], []
    for year in sorted({year for year, _ in groups}):
        for quarter in range(4):
            candidates = groups.get((year, quarter))
            if not candidates:
                raise ValueError(f'No clear photo for {year} Q{quarter+1}, review the date window')
            _, day, quality = min(candidates, key=lambda entry: entry[0])
            selected.append(quality)
            if quarter == 1:
                # At least five days apart, even with two satellites on one date.
                before = [entry for entry in earlier[year] if (day-entry[1]).days >= 5]
                if not before:
                    raise ValueError(f'No clear earlier photo for {year}, review the May window')
                additions.append(min(before, key=lambda entry: entry[0])[2])
    return selected, additions


def publish_selection():
    selected, additions = select(read(DATA/'truecolour.json'))
    target = WEB/'overview-photos.js'
    content = '// Generated by tools.overview_selection\n'
    for name, photos in [('selectedPhotos', selected), ('mayPhotos', additions)]:
        rows = ',\n'.join('  '+json.dumps(row, separators=(',', ':')) for row in photos)
        content += f'export const {name} = [\n{rows}\n];\n'
    target.write_text(content, encoding='utf8')
    print('Quarterly photos', len(selected), 'Early summer',
          sorted(p['id'] for p in additions+selected[1::4]))


if __name__ == '__main__':
    publish_selection()
