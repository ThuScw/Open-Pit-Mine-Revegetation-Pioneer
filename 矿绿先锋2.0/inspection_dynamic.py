"""On-demand reconstruction of indexed, non-preset West Pit comparison pairs."""

from functools import lru_cache
from threading import RLock

from inspection_assets import Geometry, METHOD, OVERLAP_MIN, compute_period, digest, read_json, rounded
from xilutian_assess import image_inputs, observation_grids, scene_arrays, season


_BUILD_LOCK = RLock()


@lru_cache(maxsize=3)
def input_grid(root, data_version):
    source = root / 'data/xilutian21'
    boundaries = read_json(source / 'design_zones.geojson')['features']
    zones = [{**row, 'geometry': row['properties']['analysis_geometry']}
             for row in boundaries if row['properties'].get('eligible')]
    inputs = dict((scene.id, scene) for scene, _ in image_inputs(root, source))
    anchor = min((scene.primary_band for scene in inputs.values()), key=lambda band: band.native_m)
    grids, areas = observation_grids(zones, anchor)
    return inputs, grids[20], areas


@lru_cache(maxsize=55)
def observation(root, data_version, scene_id):
    scenes, grid, _ = input_grid(root, data_version)
    scene = scenes[scene_id]
    return scene, scene_arrays(scene, {20: grid})


def track_against_presets(zone_id, base, catalog, grid, features, period):
    predecessors = [read_json(base / row['path'])['features'] for row in catalog['periods']
                    if row['zone_id'] == zone_id and row['after_date'] < period['after_date']]
    with Geometry() as geo:
        earlier = [(feature['properties'], geo.project(feature['geometry'], grid.crs))
                   for group in predecessors for feature in group if feature['properties']['category'] != 'unsupported']
        for feature in features:
            props = feature['properties']
            if props['category'] == 'unsupported':
                continue
            geom = geo.project(feature['geometry'], grid.crs)
            linked = []
            for prior, shape in earlier:
                if prior['category'] != props['category']:
                    continue
                size = geo.area(geo.intersect(geom, shape))
                proportion = size / min(props['area_ha'], prior['area_ha'])
                if proportion >= OVERLAP_MIN:
                    linked.append((prior, proportion))
            linked.sort(key=lambda row: (row[0]['after_date'], row[1], row[0]['occurrence_id']), reverse=True)
            props['parents'] = [{'occurrence_id': prior['occurrence_id'], 'overlap_fraction_of_smaller': rounded(min(1., fraction))}
                                for prior, fraction in linked]
            props['patch_id'] = linked[0][0]['patch_id'] if linked else digest('patch', props['occurrence_id'])


@lru_cache(maxsize=16)
def _reconstruct(base, key, catalog_modified):
    catalog = read_json(base / 'catalog.json')
    pair = next(item for item in read_json(base / catalog['comparison_index']['path']) if item['period_id'] == key)
    zone = next(item for item in catalog['zones'] if item['zone_id'] == pair['zone_id'])
    root = base.parent.parent
    dataset = catalog['data_version']
    inputs, grid, areas = input_grid(root, dataset)
    indexed_scenes = set(catalog['sources']['scene_ids'])
    before, after = inputs[pair['before_scene_id']], inputs[pair['after_scene_id']]
    available = [scene for scene in inputs.values() if scene.id in indexed_scenes and season(scene) == pair['season']
                 and scene.time.year in (before.time.year, after.time.year)]
    records = {scene.id: observation(root, dataset, scene.id) for scene in available}
    zone_id = zone['zone_id']
    period, features, frame, _ = compute_period(zone_id, zone['boundary_version'], zone['geometry'], pair,
                                                ['all_eligible_pairs'], records, available, grid, areas[zone_id, 20][0], {})
    if period['status'] != 'available' or abs(period['common_land_ha'] - pair['common_land_ha']) > .000002:
        raise ValueError('本地影像与已发布场景对索引有差异，请复算巡查目录后重试。')
    track_against_presets(zone_id, base, catalog, grid, features, period)
    for feature in features:
        props = feature['properties']
        props['version_id'] = digest(METHOD, feature['geometry'], props)
    period['frame_version'] = digest(METHOD, period['boundary_version'], frame)
    return {'type': 'FeatureCollection', 'period': period, 'features': features, 'frame': frame}


def reconstruct(base, period_id):
    with _BUILD_LOCK:
        return _reconstruct(base, period_id, (base / 'catalog.json').stat().st_mtime_ns)
