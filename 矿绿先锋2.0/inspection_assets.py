"""Build versioned West Pit patch and probability-sampling frame products offline."""

import argparse
import ctypes as ct
import hashlib
from itertools import combinations
import json
from pathlib import Path

import numpy as np
from rasterio.features import shapes, geometry_mask
from rasterio.warp import transform_geom

from patch_validation import _Geometry
from xilutian_assess import (CONCORDANCE, LAND_THRESHOLD, PAIR_DAYS, ROOT, WGS84,
                            change_signal, common_land, day_of_year, image_inputs, observation_grids,
                            scene_arrays, season, write_json)

METHOD = 'west-pit-patch-review-v1'
OVERLAP_MIN = .25
FRAME_METRES = 100
EPSILON_HA = 1e-7
REPEAT_MIN = .5
CATEGORY = {2: 'increase', 3: 'decrease'}


def digest(*parts):
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


class Geometry(_Geometry):
    def __enter__(self):
        super().__enter__()
        ptr = ct.c_void_p
        signatures = {
            'GEOSGeoJSONWriter_create_r': (ptr, [ptr]),
            'GEOSGeoJSONWriter_writeGeometry_r': (ptr, [ptr, ptr, ptr, ct.c_int]),
            'GEOSGeoJSONWriter_destroy_r': (None, [ptr, ptr]),
            'GEOSFree_r': (None, [ptr, ptr]),
        }
        for name, (result, arguments) in signatures.items():
            fn = getattr(self.lib, name)
            fn.restype, fn.argtypes = result, arguments
        self.writer = self.lib.GEOSGeoJSONWriter_create_r(self.ctx)
        return self

    def __exit__(self, *exc):
        self.lib.GEOSGeoJSONWriter_destroy_r(self.ctx, self.writer)
        super().__exit__(*exc)

    def geojson(self, shape, crs):
        pointer = self.lib.GEOSGeoJSONWriter_writeGeometry_r(self.ctx, self.writer, shape, -1)
        if not pointer:
            raise ValueError('无法输出分区裁切后的几何。')
        try:
            geom = json.loads(ct.string_at(pointer))
        finally:
            self.lib.GEOSFree_r(self.ctx, pointer)
        if geom['type'] == 'GeometryCollection':
            polygons = []
            for part in geom['geometries']:
                if part['type'] == 'Polygon':
                    polygons.append(part['coordinates'])
                elif part['type'] == 'MultiPolygon':
                    polygons.extend(part['coordinates'])
            geom = {'type': 'MultiPolygon', 'coordinates': polygons}
        return transform_geom(crs, WGS84, geom, precision=9)


def clipped_feature(geo, shape, zone, crs):
    result = geo.intersect(shape, zone)
    area = geo.area(result)
    if area <= EPSILON_HA:
        return None, 0.
    return {'type': 'Feature', 'geometry': geo.geojson(result, crs)}, area


def rounded(value):
    return round(float(value), 7)


def pair_catalog(zone, latest, scenes, archived=()):
    combined = {}

    def register(pair, scope):
        key = (pair['before_scene_id'], pair['after_scene_id'])
        if key not in combined:
            combined[key] = {'pair': pair, 'scopes': []}
        combined[key]['scopes'].append(scope)

    for key, scope in [('comparisons', 'adjacent'), ('reference_2021_2025_comparisons', 'fixed_2021_2025')]:
        for pair in zone[key]:
            register(pair, scope)
    if latest:
        register(latest, 'published_latest_map')

    for item in archived:
        if item['zone_id']==zone['id'] and (item['before_scene_id'],item['after_scene_id']) not in combined:
            register(item,'archived')
    nominal = {}
    for after in scenes:
        phase = season(after)
        if phase is None:
            continue
        for before in scenes:
            gap = abs(day_of_year(after) - day_of_year(before))
            if before.time.year < after.time.year and season(before) == phase and gap <= PAIR_DAYS:
                slot = (after.time.year, phase)
                rank = (after.time.year - before.time.year, gap, -after.time.timestamp(), before.id)
                if slot not in nominal or rank < nominal[slot][0]:
                    nominal[slot] = rank, before, after
    present = {(int(row['pair']['after_date'][:4]), row['pair']['season']) for row in combined.values()}
    for (year, phase), (rank, before, after) in nominal.items():
        if (year, phase) not in present:
            register({'before_scene_id': before.id, 'after_scene_id': after.id,
                      'before_date': before.time.date().isoformat(), 'after_date': after.time.date().isoformat(),
                      'season': phase, 'day_of_year_gap': rank[1]}, 'observation_gap')
    return sorted(combined.values(), key=lambda item: (item['pair']['after_date'], item['pair']['before_date'],
                                                      item['pair']['after_scene_id'], item['pair']['before_scene_id']))


def spectral_codes(old, new, area, cache):
    key = old[0].id, new[0].id
    if key not in cache:
        cache[key] = change_signal(old[1], new[1], area)
    return cache[key]


def alternative_pairs(before, after, scenes):
    """Use same years/season; shared dates can refute, but cannot corroborate a detection."""
    alternatives = {}
    for left in scenes:
        if left.time.year != before.time.year or season(left) != season(before):
            continue
        for right in scenes:
            if (right.time.year != after.time.year or season(right) != season(after) or
                    abs(day_of_year(left) - day_of_year(right)) > PAIR_DAYS):
                continue
            dates = left.time.date(), right.time.date()
            shared = sum(prior == alternate for prior, alternate in zip((before.time.date(), after.time.date()), dates))
            if shared < 2:
                alternatives.setdefault(dates, (left, right, shared == 1))
    return list(alternatives.values())


def evidence(before, after, code, support_slice, scope, area, alternatives, records, cache):
    weights = area[support_slice] * scope
    size = weights.sum()
    old, new = records[before.id][1][20], records[after.id][1][20]
    signals = {}
    for index in ('msavi2', 'nirv', 'ndre'):
        available = index in old and index in new
        delta = new[index][support_slice] - old[index][support_slice] if available else np.full(scope.shape, np.nan)
        valid = np.isfinite(delta) & scope
        signals[index] = {'mean_delta': rounded(np.average(delta[valid], weights=weights[valid])) if valid.any() else None,
                          'valid_fraction': rounded(weights[valid].sum() / size)}
    options = []
    for left, right, shares_primary in alternatives:
        other = spectral_codes(records[left.id], records[right.id], area, cache)[support_slice]
        observed = weights[other > 0].sum() / size
        repeated = weights[other == code].sum() / size
        opposite = weights[other == 5 - code].sum() / size
        if observed >= LAND_THRESHOLD:
            options.append({'before_scene_id': left.id, 'after_scene_id': right.id,
                            'before_date': left.time.date().isoformat(), 'after_date': right.time.date().isoformat(),
                            'observed_fraction': rounded(observed), 'same_direction_fraction': rounded(repeated),
                            'opposite_direction_fraction': rounded(opposite),
                            'shares_primary_overpass': shares_primary,
                            'result': 'repeat' if repeated >= REPEAT_MIN else 'reverse' if opposite >= REPEAT_MIN else 'unconfirmed'})
    corroborating = []
    dates_used = set()
    for option in sorted((row for row in options if row['result'] == 'repeat' and not row['shares_primary_overpass']),
                         key=lambda row: (-row['same_direction_fraction'], row['before_date'], row['after_date'])):
        keys = {option['before_date'], option['after_date']}
        if dates_used.isdisjoint(keys):
            dates_used.update(keys)
            corroborating.append(option)
    return signals, options, corroborating


def priority(category, area_ha, signals, options, repeats, gap):
    reverse = any(item['result'] == 'reverse' for item in options)
    ns = signals['ndre']['valid_fraction']
    amplitude = min(2., sum(abs(signals[key]['mean_delta']) / CONCORDANCE[key] for key in ('msavi2', 'nirv')) / 2)
    factors = {'area': round(min(1, area_ha / 2) * 30, 2), 'amplitude': round(amplitude / 2 * 25, 2),
               'independent_repetition': min(2, len(repeats)) * 15, 'date_match': round((1 - gap / PAIR_DAYS) * 10, 2),
               'red_edge_support': round(ns * 5, 2), 'direction_conflict': -30 if reverse else 0}
    reasons = []
    if not repeats:
        reasons.append('缺少另一组不共用日期的过境重现')
    if reverse:
        reasons.append('另组基期或评估期过境呈反向信号')
    if ns < .5:
        reasons.append('红边覆盖不足，需核对阴影、底材与观测质量')
    if area_ha < CONCORDANCE['min_patch_ha']:
        reasons.append('裁切后面积低于原规则最小面积')
    route = 'reference'
    if category == 'decrease':
        route = 'field_check' if repeats and not reverse and area_ha >= CONCORDANCE['min_patch_ha'] else 'observe'
    return {'route': route, 'priority_score': round(max(0, sum(factors.values())), 2),
            'priority_factors': factors, 'review_reasons': reasons}


def global_cells(grid, start, scope):
    rows, cols = np.nonzero(scope)
    x, y = grid.affine @ (start[1], start[0])
    col_origin, row_origin = round(x / 20), round(-y / 20)
    return {(row_origin + int(row), col_origin + int(col)) for row, col in zip(rows, cols)}


def frame(geo, grid, zone_shape, zone_id, period_id, code):
    cell = FRAME_METRES // 20
    col_offset = round(grid.affine.c / 20) % cell
    row_offset = round(-grid.affine.f / 20) % cell
    for start_row in range(-row_offset, code.shape[0], cell):
        for start_col in range(-col_offset, code.shape[1], cell):
            top, left = max(0, start_row), max(0, start_col)
            window = np.s_[top:start_row + cell, left:start_col + cell]
            block = code[window]
            if not (block > 0).any():
                continue
            transform = grid.affine @ grid.affine.translation(left, top)
            support = geo.raster(block > 0, transform)
            feature, area_ha = clipped_feature(geo, support, zone_shape, grid.crs)
            if not feature:
                continue
            alarm = bool((block == 3).any())
            crs_x, crs_y = grid.affine @ (start_col, start_row)
            unit_id = digest('grid-block', period_id, round(crs_x), round(crs_y))
            yield {**feature, 'properties': {'sample_unit_id': unit_id, 'period_id': period_id,
                                            'zone_id': zone_id, 'stratum': 'alert' if alarm else 'no_alert',
                                            'area_ha': rounded(area_ha)}}


def link_history(items, previous):
    nodes = []
    for feature, keys in items:
        props = feature['properties']
        matches = []
        for other, old_keys in nodes:
            if other['category'] != props['category'] or other['after_date'] >= props['after_date']:
                continue
            overlap = len(keys & old_keys) / min(len(keys), len(old_keys))
            if overlap >= OVERLAP_MIN:
                matches.append((other, overlap))
        matches.sort(key=lambda row: (row[0]['after_date'], row[1], row[0]['occurrence_id']), reverse=True)
        props['parents'] = [{'occurrence_id': old['occurrence_id'], 'overlap_fraction_of_smaller': rounded(overlap)}
                            for old, overlap in matches]
        inherited = matches[0][0]['patch_id'] if matches else digest('patch', props['occurrence_id'])
        props['patch_id'] = previous.get(props['occurrence_id'], {}).get('patch_id', inherited)
        nodes.append((props, keys))


def compute_period(zone_id, boundary_version, geom, pair, scopes, records, scenes, grid, area, cache):
    track = []
    old, new = records[pair['before_scene_id']], records[pair['after_scene_id']]
    before, after = old[0], new[0]
    period_id = digest('period', zone_id, before.id, after.id)
    code = spectral_codes(old, new, area, cache)
    observed = area[code > 0].sum()
    comparable = area[common_land(old[1], new[1])].sum()
    sufficient = comparable / area.sum() >= LAND_THRESHOLD
    display_code = code if sufficient else np.where(code > 0, 1, 0).astype(np.uint8)
    alternatives = alternative_pairs(before, after, scenes) if sufficient else []
    gap = abs(day_of_year(before) - day_of_year(after))
    period = {key: pair[key] for key in ('before_date', 'after_date', 'before_scene_id', 'after_scene_id', 'season')}
    period.update(zone_id=zone_id, period_id=period_id, scopes=scopes, day_of_year_gap=gap,
                  status='available' if sufficient else 'insufficient_observations', analysis_ha=rounded(area.sum()),
                  common_land_ha=rounded(comparable), observed_ha=rounded(observed),
                  unsupported_ha=rounded(area[code == 0].sum()), boundary_version=boundary_version)
    props = {key: period[key] for key in ('zone_id', 'period_id', 'boundary_version', 'before_date', 'after_date',
                                          'before_scene_id', 'after_scene_id', 'season')}
    published = pair.get('change')
    if published:
        actual = (area[code == 2].sum(), area[code == 3].sum(), area[code == 1].sum(), area[code == 0].sum())
        area_keys = ('increase_candidate_ha', 'decrease_candidate_ha', 'other_observed_ha', 'unsupported_ha')
        if not np.allclose([published[key] for key in area_keys], actual, rtol=0, atol=5.1e-6):
            raise ValueError(f'复算面积与已发布分区统计不一致 {zone_id} {period_id} {actual} {published}')
    features = []
    with Geometry() as geo:
        zone_shape = geo.project(geom, grid.crs)
        for polygon, category_code in shapes(display_code, mask=display_code >= 2, transform=grid.affine):
            category_code = int(category_code)
            category = CATEGORY[category_code]
            shape = geo.raster(geometry_mask([polygon], out_shape=grid.shape, transform=grid.affine, invert=True), grid.affine)
            feature, area_ha = clipped_feature(geo, shape, zone_shape, grid.crs)
            if feature is None:
                continue
            coordinates = np.array(polygon['coordinates'][0])
            cols, rows = (~grid.affine) @ (coordinates[:, 0], coordinates[:, 1])
            top, bottom, left, right = round(rows.min()), round(rows.max()), round(cols.min()), round(cols.max())
            window = np.s_[top:bottom, left:right]
            transform = grid.affine @ grid.affine.translation(left, top)
            mask = geometry_mask([polygon], out_shape=code[window].shape, transform=transform, invert=True)
            keys = global_cells(grid, (top, left), mask)
            signals, options, repeats = evidence(before, after, category_code, window, mask, area, alternatives, records, cache)
            occurrence_id = digest('occurrence', period_id, category, sorted(keys))
            feature['properties'] = {**props, 'occurrence_id': occurrence_id, 'category': category,
                                     'area_ha': rounded(area_ha), 'pixels': len(keys), 'signals': signals,
                                     'repeat_comparisons': options, 'independent_repetitions': repeats,
                                     **priority(category, area_ha, signals, options, repeats, gap)}
            features.append(feature)
            track.append((feature, keys))
        missing = (area > 0) & (code == 0)
        if missing.any():
            feature, area_ha = clipped_feature(geo, geo.raster(missing, grid.affine), zone_shape, grid.crs)
            if feature:
                occurrence_id = digest('missing', period_id)
                feature['properties'] = {**props, 'occurrence_id': occurrence_id, 'category': 'unsupported',
                                         'area_ha': rounded(area_ha), 'route': 'observe', 'priority_score': None,
                                         'patch_id': digest('patch', occurrence_id), 'parents': [],
                                         'review_reasons': ['云、影、水或有效波段不足，缺少共同陆地观测']}
                features.append(feature)
        units = list(frame(geo, grid, zone_shape, zone_id, period_id, display_code)) if sufficient else []
    period['increase_candidate_ha'] = rounded(sum(feature['properties']['area_ha'] for feature in features
                                                 if feature['properties']['category'] == 'increase')) if sufficient else None
    period['decrease_candidate_ha'] = rounded(sum(feature['properties']['area_ha'] for feature in features
                                                 if feature['properties']['category'] == 'decrease')) if sufficient else None
    period['other_observed_ha'] = rounded(area[code == 1].sum()) if sufficient else None
    period['candidate_count'] = sum(feature['properties']['category'] in CATEGORY.values() for feature in features)
    period['field_priority_count'] = sum(feature['properties']['route'] == 'field_check' for feature in features)
    period['followup_observation_count'] = sum(feature['properties']['route'] == 'observe' for feature in features)
    period['population_by_stratum'] = {key: sum(unit['properties']['stratum'] == key for unit in units)
                                       for key in ('alert', 'no_alert')}
    return period, features, units, track


def comparison_index(catalog, scenes, records, areas):
    presets = {row['period_id'] for row in catalog['periods']}
    zones = [zone for zone in catalog['zones'] if zone['eligible']]
    pairs = []
    for before, after in combinations(scenes, 2):
        phase = season(before)
        gap = abs(day_of_year(before) - day_of_year(after))
        if not phase or phase != season(after) or before.time.year == after.time.year or gap > PAIR_DAYS:
            continue
        common = common_land(records[before.id][1], records[after.id][1])
        for zone in zones:
            zone_id = zone['zone_id']
            area = areas[zone_id, 20][0]
            common_area = area[common].sum()
            if common_area < LAND_THRESHOLD * area.sum():
                continue
            key = digest('period', zone_id, before.id, after.id)
            pairs.append({'period_id': key, 'zone_id': zone_id, 'before_date': before.time.date().isoformat(),
                          'after_date': after.time.date().isoformat(), 'before_scene_id': before.id,
                          'after_scene_id': after.id, 'season': phase, 'day_of_year_gap': gap,
                          'boundary_version': zone['boundary_version'], 'common_land_ha': rounded(common_area),
                          'common_land_fraction': rounded(common_area / area.sum()), 'preset': key in presets})
    return sorted(pairs, key=lambda row: (row['zone_id'], row['after_date'], row['before_date'], row['period_id']))


def build(root, output, source=None):
    source = source or root / 'data/xilutian21'
    assessment = read_json(source / 'assessment.json')
    archive_path = root/'data/coverage/historical_periods.json'
    archived = read_json(archive_path) if archive_path.exists() else []
    boundaries = {feature['properties']['id']: feature for feature in read_json(source / 'design_zones.geojson')['features']}
    active = [{**feature, 'geometry': feature['properties']['analysis_geometry']}
              for feature in boundaries.values() if feature['properties'].get('eligible')]
    from xilutian_assess import cached_scene_arrays
    inputs = image_inputs(root, source)
    anchor = min((scene.primary_band for scene, _ in inputs), key=lambda band: band.native_m)
    grids, areas = observation_grids(active, anchor)
    grid = grids[20]
    records = {scene.id: (scene, az) for scene, _ in inputs if 20 in (az := cached_scene_arrays(scene, grids))}
    scenes = [record[0] for record in records.values()]
    latest = next((item for item in assessment['maps'] if item['id'] == 'change'), None)
    latest = {**latest, 'season': season(records[latest['after_scene_id']][0])} if latest else None
    previous_features = {}
    previous_catalog = output / 'catalog.json'
    if previous_catalog.exists():
        for row in read_json(previous_catalog)['periods']:
            for feature in read_json(output / row['path'])['features']:
                previous_features[feature['properties']['occurrence_id']] = feature
    previous = {key: feature['properties'] for key, feature in previous_features.items()}
    catalog = {'schema_version': 1, 'method': METHOD, 'crs': grid.crs.to_string(), 'frame_metres': FRAME_METRES,
               'rules': CONCORDANCE, 'quality_threshold': LAND_THRESHOLD, 'periods': [], 'zones': [],
               'scope': '设计参照区的共同有效 Sentinel-2 候选，未获独立现场确认',
               'sources': {'assessment_sha256': hashlib.sha256((source / 'assessment.json').read_bytes()).hexdigest(),
                           'boundaries_sha256': hashlib.sha256((source / 'design_zones.geojson').read_bytes()).hexdigest(),
                           'scene_ids': list(records)}}
    for zone in assessment['zones']:
        zone_id = zone['id']
        boundary = boundaries[zone_id]
        geom = boundary['properties'].get('analysis_geometry')
        catalog['zones'].append({'id': zone_id, 'zone_id': zone_id, 'name': zone['name'], 'eligible': zone['eligible'],
                                 'geometry': geom or boundary['geometry'], 'analysis_ha': zone['analysis_area_ha'],
                                 'boundary_version': digest('boundary', zone_id, geom or boundary['geometry']),
                                 'geometry_status': zone['geometry_status']})
        if not zone['eligible']:
            continue
        area = areas[zone_id, 20][0]
        cache = {}
        pending, track = [], []
        for record in pair_catalog(zone, latest, scenes, archived):
            pair, scopes = record['pair'], record['scopes']
            period, features, units, trace = compute_period(zone_id, catalog['zones'][-1]['boundary_version'],
                                                          geom, pair, scopes, records, scenes, grid, area, cache)
            track.extend(trace)
            pending.append((period, features, units))
        link_history(track, previous)
        for period, features, units in pending:
            for feature in features:
                props = feature['properties']
                old = previous_features.pop(props['occurrence_id'], None)
                if old and props['category'] == 'unsupported':
                    props['patch_id'] = old['properties']['patch_id']
                props['version_id'] = digest(METHOD, feature['geometry'], props)
                if old and old['properties']['version_id'] != props['version_id']:
                    write_json(output / 'versions' / f"{old['properties']['version_id']}.json", old, compact=True)
            period['frame_version'] = digest(METHOD, period['boundary_version'], units)
            path = f"products/{period['period_id']}.json"
            write_json(output / path, {'type': 'FeatureCollection', 'features': features, 'frame': units}, compact=True)
            catalog['periods'].append({**period, 'path': path})
    for old in previous_features.values():
        write_json(output / 'versions' / f"{old['properties']['version_id']}.json", old, compact=True)
    index = comparison_index(catalog, scenes, records, areas)
    catalog['comparison_index'] = {'path': 'comparable_pairs.json', 'count': len(index),
                                   'preset_count': sum(row['preset'] for row in index), 'version': digest(index)}
    write_json(output / 'comparable_pairs.json', index, compact=True)
    catalog['data_version'] = digest(METHOD, catalog, [hashlib.sha256((output / row['path']).read_bytes()).hexdigest()
                                                      for row in catalog['periods']])
    write_json(output / 'catalog.json', catalog)
    return catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    catalog = build(args.root, args.output or args.root / 'data/inspection23')
    print(f"{catalog['data_version']}: {len(catalog['periods'])} periods; "
          f"{sum(row['candidate_count'] for row in catalog['periods'])} candidates")


if __name__ == '__main__':
    main()
