"""Georeferenced plot observations and comparable vegetation change."""

from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from hashlib import file_digest
from pathlib import Path
import json
import math
import re

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.features import geometry_mask, shapes
from rasterio.transform import Affine, from_origin
from rasterio.warp import Resampling, reproject, transform, transform_geom
from scipy.ndimage import binary_dilation, label


PROCESSING_VERSION = 'greening-pixels-v2'
UTC_PLUS_8 = timezone(timedelta(hours=8))
WGS84 = CRS.from_epsg(4326)
QUALITY_THRESHOLD = .8
MAX_MAP_CELLS = 25_000
SCL_BAD = (0, 1, 2, 3, 7, 8, 9, 10, 11)
LEGEND = {
    'unknown': '缺测', 'observed': '有效观测', 'stable': '未发生分类转换',
    'uncertain': '变化未能确认', 'gain': '新增复绿候选', 'loss': '覆盖损失候选',
    'retained': '新增后保持', 'persistent_exposure': '持续低覆盖候选',
    'redegraded': '再次低覆盖候选',
}
QUALITY_LEGEND = {
    0: '无影像或无效值', 1: '有效陆地', 2: '水面', 3: '云', 4: '阴影', 5: '冰雪',
    6: '质量排除区邻接像元', 7: '分类不确定', 8: '高气溶胶',
}
ALIASES = {
    'b02': 'blue', 'blue': 'blue', 'b03': 'green', 'green': 'green',
    'b04': 'red', 'red': 'red', 'b08': 'nir', 'nir': 'nir',
    'b05': 'rededge', 'rededge': 'rededge', 'rededge1': 'rededge',
    'b8a': 'narrow_nir', 'b08a': 'narrow_nir', 'narrownir': 'narrow_nir',
    'b11': 'swir', 'swir': 'swir', 'swir1': 'swir', 'scl': 'scl',
    'fmask': 'fmask',
}


@dataclass
class Band:
    path: Path
    index: int
    name: str
    scale: float
    offset: float
    nodata: float | None
    native_m: float
    crs: CRS
    affine: Affine
    shape: tuple
    sha256: str
    href: str | None = None


@dataclass
class Scene:
    id: str
    item_id: str
    time: datetime
    source: str
    family: str
    platform: str
    overpass_key: str | None
    tile: str | None
    mirror_id: str | None
    bbox: list | None
    bands: dict
    crop_sha256: str | None
    legacy: bool

    @property
    def quality_band(self):
        return self.bands['fmask' if self.family == 'hls' else 'scl']

    @property
    def primary_band(self):
        return max((self.bands['red'], self.bands['nir']), key=lambda band: band.native_m)


@dataclass
class Grid:
    crs: CRS
    affine: Affine
    shape: tuple
    area_ha: np.ndarray
    center: np.ndarray

    @property
    def resolution(self):
        return self.affine.a


def _metadata(path):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}


def _sha256(path, expected=None):
    with path.open('rb') as source:
        actual = file_digest(source, 'sha256').hexdigest()
    if expected and actual != expected.lower():
        raise ValueError(f'影像校验失败：{path.name}')
    return actual


def _utc(value):
    if not isinstance(value, str) or 'T' not in value:
        raise ValueError('影像元数据须包含具体 UTC 采集时刻')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as error:
        raise ValueError('影像采集时刻格式无效') from error
    if result.tzinfo is None:
        raise ValueError('影像采集时刻须包含时区')
    return result.astimezone(timezone.utc)


def _band_name(value, family, product):
    if not value:
        return None
    key = re.sub(r'[^a-z0-9]', '', str(value).lower())
    if family == 'hls':
        if product == 'L30':
            return {'b05': 'nir', 'b06': 'swir'}.get(key, ALIASES.get(key))
        if key in ('b08', 'nir'):
            return 'wide_nir'
        if key in ('b8a', 'b08a'):
            return 'nir'
    return ALIASES.get(key)


def _native_resolution(dataset):
    affine = dataset.transform
    if dataset.crs.is_projected:
        return float(max(math.hypot(affine.a, affine.d), math.hypot(affine.b, affine.e))
                     * dataset.crs.linear_units_factor[1])
    center = (dataset.width / 2, dataset.height / 2)
    points = [affine * point for point in (center, (center[0] + 1, center[1]),
                                           (center[0], center[1] + 1))]
    geographic = transform(dataset.crs, WGS84, *zip(*points))
    lon, lat = geographic[0][0], geographic[1][0]
    xs, ys = transform(dataset.crs, _utm(lon, lat), *zip(*points))
    return max(math.hypot(x - xs[0], y - ys[0]) for x, y in zip(xs[1:], ys[1:]))


def _utm(lon, lat):
    zone = max(1, min(60, math.floor((lon + 180) / 6) + 1))
    if not -80 <= lat <= 84:
        return CRS.from_epsg(3413 if lat > 0 else 3031)
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)


def _make_band(dataset, path, index, name, info, digest, *, preapplied=False, legacy=False):
    if not dataset.crs:
        raise ValueError(f'影像缺少坐标系：{path.name}')
    tags = {key.lower(): value for key, value in dataset.tags(index).items()}
    resolution = _native_resolution(dataset)
    scale = tags.get('scale_factor', dataset.scales[index - 1])
    offset = tags.get('add_offset', dataset.offsets[index - 1])
    if scale == 1 and legacy and dataset.dtypes[index - 1].startswith(('uint', 'int')):
        scale = .0001
    nodata = info.get('nodata', dataset.nodatavals[index - 1])
    if legacy and nodata is None:
        nodata = 0
    if name in ('scl', 'fmask'):
        scale, offset = 1, 0
    else:
        scale = float(info.get('scale', scale))
        offset = 0 if preapplied else float(info.get('offset', offset))
        if not math.isfinite(scale) or scale <= 0 or not math.isfinite(offset):
            raise ValueError(f'波段缩放或偏移无效：{path.name}')
    # The crop grid may already be coarser than the original band.
    native_m = max(resolution, float(info.get('native_pixel_m') or info.get('spatial_resolution') or 0))
    return Band(path, index, name, scale, offset, nodata, native_m, dataset.crs,
                dataset.transform, (dataset.height, dataset.width), digest, info.get('href'))


def _scene(root, path):
    path = Path(path)
    if not path.is_absolute():
        path = Path(root) / path
    path = path.resolve()
    if path.is_dir():
        path = path / 'scene.json'
    manifest = path.suffix.lower() == '.json'
    meta = _metadata(path if manifest else path.with_suffix('.json'))
    if not manifest and path.name == 'scene.tif' and isinstance(meta.get('bands'), dict):
        # Imported stacks exist for older tools. Use the accompanying native bands.
        path = path.with_suffix('.json')
        manifest = True
    if not manifest:
        with rasterio.open(path) as dataset:
            meta = {**{key.lower(): value for key, value in dataset.tags().items()}, **meta}
    scene_id = meta.get('scene_id') or meta.get('import_id') or meta.get('item_id') or meta.get('id') or path.stem
    item_id = meta.get('item_id') or meta.get('id') or scene_id
    source = str(meta.get('source') or ('sentinel2-l2a' if manifest else 'sentinel2-l2a-archive'))
    product = 'L30' if 'L30' in f'{scene_id} {source}'.upper() else 'S30'
    family = 'hls' if 'hls' in f'{scene_id} {source}'.lower() else 'sentinel2'
    platform = meta.get('platform') or (item_id.split('_')[0] if family == 'sentinel2' else product)
    tile = meta.get('tile')
    if not tile:
        match = re.search(r'(?:^|[._])T?(\d{2}[A-Z]{3})(?:[._]|$)', item_id)
        tile = match.group(1) if match else None
    bands = {}
    digest = None
    if manifest:
        for key, info in meta.get('bands', {}).items():
            name = _band_name(key, family, product)
            if name is None:
                continue
            band_path = (path.parent / info['file']).resolve()
            if not band_path.is_relative_to(path.parent):
                raise ValueError('波段影像须位于场景目录内')
            with rasterio.open(band_path) as dataset:
                bands[name] = _make_band(dataset, band_path, 1, name, info,
                                         _sha256(band_path, info.get('sha256')))
    else:
        digest = _sha256(path, meta.get('crop_sha256'))
        sources = meta.get('sources') or []
        with rasterio.open(path) as dataset:
            for index, description in enumerate(dataset.descriptions, 1):
                source_info = sources[index - 1] if len(sources) >= index else {}
                name = _band_name(source_info.get('band'), family, product)
                if index <= 4 and family == 'sentinel2':
                    name = ('red', 'green', 'nir', 'scl')[index - 1]
                name = name or _band_name(description, family, product)
                if name is None or name in bands:
                    continue
                raster_info = (source_info.get('raster_metadata') or [{}])[0]
                info = {**source_info, **raster_info}
                bands[name] = _make_band(dataset, path, index, name, info, digest,
                                         preapplied=meta.get('boa_offset_applied') is True,
                                         legacy=bool(sources) and family == 'sentinel2')
    required = {'red', 'nir', 'fmask' if family == 'hls' else 'scl'}
    if not required <= bands.keys():
        raise ValueError(f'场景缺少必要的反射率波段或质量层：{scene_id}')
    return Scene(str(scene_id), str(item_id), _utc(meta.get('acquired_utc') or meta.get('datetime')), source,
                 family, str(platform), meta.get('overpass_key'), tile, meta.get('asset_item_id'), meta.get('bbox_wgs84'),
                 bands, digest or meta.get('crop_sha256'), not manifest and bool(meta.get('crop_sha256')))


def _settings(plot, calibration):
    calibration = calibration or {}
    configured = 'ndvi_soil' in calibration or 'ndvi_vegetation' in calibration
    if configured and (any(key not in calibration for key in ('ndvi_soil', 'ndvi_vegetation')) or
                       any(not str(calibration.get(key) or '').strip() for key in ('version', 'source'))):
        raise ValueError('FVC 校准需同时登记裸土及全覆盖端点、版本和样本来源')
    soil = float(calibration.get('ndvi_soil', .10))
    vegetation = float(calibration.get('ndvi_vegetation', .80))
    if not -1 <= soil < vegetation <= 1:
        raise ValueError('FVC 端点须介于 -1 至 1，且裸土端点应低于全覆盖端点')
    parameters = {'mode': 'calibrated' if configured else 'assumed', 'ndvi_soil': soil,
                  'ndvi_vegetation': vegetation, 'version': str(calibration['version']) if configured else 'assumed-v1',
                  'source': str(calibration['source']) if configured else '演示假设端点，尚缺抚顺当地独立样方核验'}
    supplied_target = plot.get('target_fvc')
    target = float(supplied_target) if supplied_target is not None else None
    user_transition = calibration.get('transition_fvc')
    transition = float(user_transition) if user_transition is not None else (.5 if target is None else target)
    exposure = float(calibration.get('exposure_fvc', min(.20, transition / 2)))
    minimum = float(calibration.get('min_change_pp', 10))
    patch = calibration.get('min_patch_ha')
    patch = float(patch) if patch is not None else None
    if not (0 <= exposure <= transition <= 1 and 0 <= minimum <= 100 and
            (target is None or 0 <= target <= 1) and
            (patch is None or math.isfinite(patch) and patch >= 0)):
        raise ValueError('覆盖度阈值、最小变化幅度或斑块面积无效')
    return parameters, {'target_fvc': target, 'transition_fvc': transition,
                        'transition_source': 'user' if user_transition is not None else (
                            'registered' if target is not None else 'assumed'),
                        'exposure_fvc': exposure, 'min_change_pp': minimum, 'min_patch_ha': patch}


def _rings(geometry):
    if geometry['type'] == 'Polygon':
        return [geometry['coordinates']]
    if geometry['type'] == 'MultiPolygon':
        return geometry['coordinates']
    raise ValueError('地块边界须为 GeoJSON Polygon 或 MultiPolygon')


def _plot_geometry(plot):
    geometry = plot['geometry']
    exclusions = plot.get('exclusions') or []
    if not exclusions:
        return geometry
    if geometry['type'] != 'Polygon' or any(item.get('type') != 'Polygon' or
                                            len(item['coordinates']) != 1 for item in exclusions):
        raise ValueError('排除区须为主地块中的单外环多边形')
    return {'type': 'Polygon', 'coordinates': [*geometry['coordinates'],
                                               *(item['coordinates'][0] for item in exclusions)]}


def _clip_ring(ring, axis, edge, keep_above):
    if not ring:
        return []
    clipped = []
    previous = ring[-1]
    for current in ring:
        inside = (current[axis] >= edge) if keep_above else (current[axis] <= edge)
        prev_inside = (previous[axis] >= edge) if keep_above else (previous[axis] <= edge)
        if inside != prev_inside:
            fraction = (edge - previous[axis]) / (current[axis] - previous[axis])
            other = previous[1 - axis] + fraction * (current[1 - axis] - previous[1 - axis])
            clipped.append((edge, other) if axis == 0 else (other, edge))
        if inside:
            clipped.append(current)
        previous = current
    return clipped


def _cell_overlap(polygons, row, col):
    area = 0.
    for polygon in polygons:
        for ring_index, ring in enumerate(polygon):
            clipped = _clip_ring(ring, 0, col, True)
            clipped = _clip_ring(clipped, 0, col + 1, False)
            clipped = _clip_ring(clipped, 1, row, True)
            clipped = _clip_ring(clipped, 1, row + 1, False)
            pairs = zip(clipped, clipped[1:] + clipped[:1])
            ring_area = abs(sum((a[0] - col) * (b[1] - row) - (b[0] - col) * (a[1] - row)
                                for a, b in pairs)) / 2
            area += ring_area if ring_index == 0 else -ring_area
    return max(0., min(area, 1.))


def _grid(geometry, anchor, cache, *, max_cells=2_000_000):
    affine = anchor.affine
    north_up_m = (anchor.crs.is_projected and anchor.crs.linear_units_factor[1] == 1 and
                  affine.a > 0 > affine.e and affine.b == affine.d == 0)
    resolution = anchor.native_m
    if north_up_m:
        crs, x_origin, y_origin = anchor.crs, affine.c, affine.f
        x_origin %= resolution
        y_origin %= resolution
    else:
        lon, lat = _rings(geometry)[0][0][0][:2]
        crs, x_origin, y_origin = _utm(lon, lat), 0., 0.
    key = crs, resolution, round(x_origin, 6), round(y_origin, 6)
    if key in cache:
        return cache[key]
    projected = transform_geom(WGS84, crs, geometry)
    rings = _rings(projected)
    vertices = [point[:2] for polygon in rings for ring in polygon for point in ring]
    x, y = zip(*vertices)
    x_index = [round((value - x_origin) / resolution, 9) for value in x]
    y_index = [round((value - y_origin) / resolution, 9) for value in y]
    x_left, y_top = math.floor(min(x_index)), math.ceil(max(y_index))
    left, top = x_origin + x_left * resolution, y_origin + y_top * resolution
    width = max(1, math.ceil(max(x_index)) - x_left)
    height = max(1, y_top - math.floor(min(y_index)))
    if width * height > max_cells:
        raise ValueError(f'所选地块超过 {max_cells:,} 个原生尺度网格，请缩小分析范围或选择较低分辨率的影像')
    output = from_origin(left, top, resolution, resolution)
    shape = height, width
    center = geometry_mask([projected], out_shape=shape, transform=output, invert=True)
    edges = {'type': 'MultiLineString', 'coordinates': [ring for polygon in rings for ring in polygon]}
    edge = geometry_mask([edges], out_shape=shape, transform=output, all_touched=True, invert=True)
    weights = center.astype(float)
    pixel_rings = [[[(~output) @ tuple(vertex[:2]) for vertex in ring[:-1]] for ring in polygon]
                   for polygon in rings]
    for row, col in zip(*np.where(edge)):
        weights[row, col] = _cell_overlap(pixel_rings, row, col)
    weights[weights < 1e-10] = 0
    grid = Grid(crs, output, shape, weights * resolution ** 2 / 10_000, center)
    cache[key] = grid
    return grid


def _warp(array, band, target, method, *, missing=0.):
    if (band.crs, band.affine, band.shape) == (target.crs, target.affine, target.shape):
        return array
    result = np.full(target.shape, missing, dtype=array.dtype)
    # Zero is a real QA class and a real value in fractional-support masks.
    # GDAL can remap valid zero to one when zero is reserved as destination nodata.
    # Preserve all input codes; the prefilled destination supplies the exterior.
    reproject(array, result, src_transform=band.affine, src_crs=band.crs,
              dst_transform=target.affine, dst_crs=target.crs, init_dest_nodata=False,
              resampling=method)
    return result


def _complete_support(good, band, target):
    if (band.crs, band.affine, band.shape) == (target.crs, target.affine, target.shape):
        return good
    # Include the immediate area outside the source; average without a border
    # normalizes only the intersecting observations at the edge of a crop.
    padded = np.pad(good.astype(np.float32), 1)
    padded_band = replace(band, shape=padded.shape, affine=band.affine @ Affine.translation(-1, -1))
    return _warp(padded, padded_band, target, Resampling.average) >= 1 - 1e-6


def _divide(numerator, denominator, valid):
    return np.divide(numerator, denominator, out=np.full_like(numerator, np.nan),
                     where=valid & (np.abs(denominator) > 1e-10))


def _arrays(scene, grid, optional_grids, parameters):
    with ExitStack() as stack:
        datasets = {}

        def read_band(band):
            if band.path not in datasets:
                datasets[band.path] = stack.enter_context(rasterio.open(band.path))
            array = datasets[band.path].read(band.index, masked=True)
            raw = array.data
            good = ~np.ma.getmaskarray(array) & np.isfinite(raw)
            if band.nodata is not None:
                good &= raw != band.nodata
            return raw, good

        qa_band = scene.quality_band
        qa, qa_valid = read_band(qa_band)
        reasons = np.zeros(qa.shape, dtype=np.uint8)
        if scene.family == 'hls':
            qa = qa.astype(np.uint16)
            clear = qa_valid & ((qa & 31) == 0) & ((qa & 192) != 192)
            water = (qa & 32) != 0
            reasons[qa_valid & ((qa & 192) == 192)] = 8
            reasons[qa_valid & ((qa & 4) != 0)] = 6
            reasons[qa_valid & ((qa & 3) != 0)] = 3
            reasons[qa_valid & ((qa & 8) != 0)] = 4
            reasons[qa_valid & ((qa & 16) != 0)] = 5
        else:
            clear = qa_valid & np.isin(qa, (4, 5, 6)) & ~binary_dilation(np.isin(qa, SCL_BAD) | ~qa_valid)
            water = qa == 6
            reasons[qa_valid & np.isin(qa, (4, 5, 6)) & ~clear] = 6
            reasons[qa_valid & (qa == 7)] = 7
            reasons[qa_valid & np.isin(qa, (8, 9, 10))] = 3
            reasons[qa_valid & np.isin(qa, (2, 3))] = 4
            reasons[qa_valid & (qa == 11)] = 5
        qa_class = np.where(clear, np.where(water, 2, 1), 0).astype(np.uint8)
        qa_at_grid = _warp(qa_class, qa_band, grid, Resampling.nearest)
        cache = {}

        def reflectance(name, target):
            key = name, target.affine, target.shape
            if key not in cache:
                band = scene.bands[name]
                raw, good = read_band(band)
                qa_native = _warp(qa_class, qa_band, band, Resampling.nearest)
                good &= qa_native != 0
                reflect = raw.astype(np.float64) * band.scale + band.offset
                if scene.legacy:
                    good &= raw > 0
                scaled = _warp(np.where(good, reflect, np.nan), band, target,
                               Resampling.average, missing=np.nan)
                cache[key] = np.where(_complete_support(good, band, target), scaled, np.nan)
            return cache[key]

        red, nir = reflectance('red', grid), reflectance('nir', grid)
        valid = (qa_at_grid != 0) & np.isfinite(red) & np.isfinite(nir) & ((red + nir) > .01)
        if scene.legacy and 'green' in scene.bands:
            valid &= np.isfinite(reflectance('green', grid))
        land = valid & (qa_at_grid == 1)
        ndvi = _divide(nir - red, nir + red, land)
        fvc = np.clip((ndvi - parameters['ndvi_soil']) /
                      (parameters['ndvi_vegetation'] - parameters['ndvi_soil']), 0, 1) * 100
        maps = {
            'ndvi': (grid, ndvi), 'savi': (grid, _divide(1.5 * (nir - red), nir + red + .5, land)),
            'evi2': (grid, _divide(2.5 * (nir - red), nir + 2.4 * red + 1, land)), 'fvc': (grid, fvc),
        }
        if 'ndre' in optional_grids:
            target = optional_grids['ndre']
            edge, narrow = reflectance('rededge', target), reflectance('narrow_nir', target)
            land_optional = _warp(qa_class, qa_band, target, Resampling.nearest) == 1
            maps['ndre'] = target, _divide(narrow - edge, narrow + edge, land_optional & ((narrow + edge) > .01))
        if 'bsi' in optional_grids:
            target = optional_grids['bsi']
            bare = reflectance('swir', target) + reflectance('red', target)
            bsi_nir = 'wide_nir' if 'wide_nir' in scene.bands else 'nir'
            green = reflectance(bsi_nir, target) + reflectance('blue', target)
            land_optional = _warp(qa_class, qa_band, target, Resampling.nearest) == 1
            maps['bsi'] = target, _divide(bare - green, bare + green, land_optional & ((bare + green) > .01))
    water = valid & (qa_at_grid == 2)
    reasons = _warp(reasons, qa_band, grid, Resampling.nearest)
    reasons[land] = 1
    reasons[water] = 2
    return maps, valid, land, water, reasons


def _hectares(area, mask):
    return float(area[mask].sum())


def _mean(values, area, mask):
    weights = area[mask]
    return float(np.average(values[mask], weights=weights)) if weights.sum() > 0 else None


def _stats(array, grid):
    valid = np.isfinite(array) & (grid.area_ha > 0)
    good = array[valid]
    return {'median': float(np.median(good)) if good.size else None,
            'p10': float(np.percentile(good, 10)) if good.size else None,
            'mean': _mean(array, grid.area_ha, valid),
            'valid_ha': _hectares(grid.area_ha, valid), 'pixel_count': int(good.size)}


OPTIONAL_INDICES = {'ndre': ('rededge', 'narrow_nir'), 'bsi': ('red', 'nir', 'blue', 'swir')}


def _optional_grids(scenes, geometry, cache):
    optional = {}
    for metric, names in OPTIONAL_INDICES.items():
        compatible = [scene for scene in scenes if all(name in scene.bands for name in names)]
        if compatible:
            anchor = max((scene.bands[name] for scene in compatible for name in names), key=lambda band: band.native_m)
            optional[metric] = _grid(geometry, anchor, cache)
    return optional


def _observation(scene, plot, geometry, grid, cache, parameters, thresholds):
    optional = _optional_grids([scene], geometry, cache)
    maps, valid, land, water, reasons = _arrays(scene, grid, optional, parameters)
    return _describe(scene, plot, grid, maps, valid, land, water, reasons, parameters, thresholds), maps, reasons


def _describe(scene, plot, grid, maps, valid, land, water, reasons, parameters, thresholds):
    area = grid.area_ha
    planned = float(area.sum())
    spatial_land = land & (area > 0)
    land_ha = _hectares(area, spatial_land)
    qc = land_ha / planned if planned else 0.
    valid_ha = _hectares(area, valid)
    target = thresholds['target_fvc']
    fvc = maps['fvc'][1]
    at_target = _hectares(area, spatial_land & (fvc >= target * 100)) if target is not None and land_ha else None
    centers = int(grid.center.sum())
    legacy_land = land & grid.center
    legacy_quality = int(legacy_land.sum()) / centers if centers else 0.
    ndvi = maps['ndvi'][1]
    idx = {name: _stats(array, target_grid) for name, (target_grid, array) in maps.items()}
    quality = 'no_valid' if not land_ha else 'accepted' if qc >= QUALITY_THRESHOLD else 'partial'
    return {
        'scene_id': scene.id, 'datetime': scene.time.isoformat().replace('+00:00', 'Z'),
        'acquired_utc': scene.time.isoformat().replace('+00:00', 'Z'),
        'datetime_local': scene.time.astimezone(UTC_PLUS_8).isoformat(),
        'date': scene.time.date().isoformat(), 'cell_id': plot['id'], 'boundary_version': plot.get('version'),
        'ndvi': float(np.median(ndvi[legacy_land])) if legacy_quality >= QUALITY_THRESHOLD else None,
        'valid_fraction': int((valid & grid.center).sum()) / centers if centers else 0.,
        'land_valid_fraction': legacy_quality, 'water_ha': _hectares(area, water),
        'source_resolution_m': scene.primary_band.native_m, 'crop_sha256': scene.crop_sha256,
        'processing_version': PROCESSING_VERSION, 'quality_threshold': QUALITY_THRESHOLD,
        'water_method': 'SCL6' if scene.family == 'sentinel2' else 'Fmask5',
        'metrics': {'planned_ha': planned, 'valid_ha': land_ha, 'missing_ha': max(0., planned - land_ha),
                    'mean_fvc_pct': idx['fvc']['mean'],
                    'green_equivalent_ha': float(np.sum(fvc[spatial_land] * area[spatial_land]) / 100) if land_ha else None,
                    'target_area_ha': at_target, 'target_pct': 100 * at_target / land_ha if at_target is not None else None,
                    'indices': idx},
        'quality': {'status': quality, 'valid_fraction': valid_ha / planned if planned else 0.,
                    'land_valid_fraction': qc, 'valid_pixel_count': int(spatial_land.sum()),
                    'quality_threshold': QUALITY_THRESHOLD, 'mask_type': scene.quality_band.name.upper(),
                    'area_by_code_ha': {str(code): _hectares(area, reasons == code) for code in QUALITY_LEGEND}},
        'provenance': {'source': scene.source, 'platform': scene.platform, 'overpass_key': scene.overpass_key,
                       'item_id': scene.item_id, 'tile': scene.tile, 'crop_bbox_wgs84': scene.bbox,
                       'calibration': parameters, 'thresholds': thresholds, 'resolution_m': grid.resolution,
                       'grid_crs': grid.crs.to_string(), 'qa_method': (
                           'clear SCL 4/5/6; one native QA pixel four-neighbour buffer around invalid classes'
                           if scene.family == 'sentinel2' else 'Fmask bits 0–4 and high aerosol excluded; bit 5 water'),
                       'bands': {name: {'index': band.index, 'scale': band.scale, 'offset': band.offset,
                                        'native_m': band.native_m, 'sha256': band.sha256, 'href': band.href}
                                 for name, band in scene.bands.items()},
                       'index_bands': {name: (['narrow_nir', 'rededge'] if name == 'ndre' else
                                              ['swir', 'red', 'wide_nir' if 'wide_nir' in scene.bands else 'nir', 'blue']
                                              if name == 'bsi' else ['red', 'nir']) for name in maps},
                       'index_resolution_m': {name: target_grid.resolution for name, (target_grid, _) in maps.items()}},
    }


def _geography(grid):
    height, width = grid.shape
    rows, cols = np.indices((height + 1, width + 1))
    x, y = grid.affine @ (cols.ravel(), rows.ravel())
    lon, lat = transform(grid.crs, WGS84, x, y)
    coordinates = np.column_stack((lon, lat)).reshape(height + 1, width + 1, 2)
    return {'crs': 'EPSG:4326', 'bounds': [min(lon), min(lat), max(lon), max(lat)],
            'width': width, 'height': height, 'corners': coordinates.round(8).tolist(),
            'source_crs': grid.crs.to_string(), 'resolution_m': grid.resolution}


def _matrix(grid, values, decimals=4):
    valid = np.isfinite(values) & (grid.area_ha > 0)
    matrix = np.full(grid.shape, None, dtype=object)
    matrix[valid] = values[valid].round(decimals)
    return matrix.tolist()


def _patch_mask(mask, area, minimum):
    groups, _ = label(mask)
    totals = np.bincount(groups.ravel(), weights=area.ravel())
    return (groups > 0) & (totals[groups] + 1e-10 >= minimum)


def _classes(fvc_maps, common, grid, thresholds):
    count = len(fvc_maps)
    area = grid.area_ha
    base = fvc_maps[0]
    current = fvc_maps[-1]
    threshold = thresholds['transition_fvc'] * 100
    low = thresholds['exposure_fvc'] * 100
    min_delta = thresholds['min_change_pp']
    minimum = thresholds['min_patch_ha']
    delta = np.where(common, current - base, np.nan)
    empty = np.zeros(grid.shape, dtype=bool)
    raw_gain = common & (base < threshold) & (current >= threshold)
    raw_loss = common & (base >= threshold) & (current < threshold)
    gain = _patch_mask(raw_gain & (delta >= min_delta), area, minimum)
    loss = _patch_mask(raw_loss & (-delta >= min_delta), area, minimum)
    persistent = empty
    initial = empty
    retained = empty
    redegraded = empty
    if count >= 2:
        persistent = _patch_mask(common & np.all(np.asarray(fvc_maps) <= low, axis=0), area, minimum)
    if count == 3:
        middle = fvc_maps[1]
        initial = _patch_mask(common & (base < threshold) & (middle >= threshold) &
                              (middle - base >= min_delta), area, minimum)
        retained = initial & (current >= threshold)
        redegraded = _patch_mask(common & (base >= threshold) & (middle <= low) & (current <= low) &
                                 (base - middle >= min_delta) & (-delta >= min_delta), area, minimum)

    codes = {'unknown': 1, 'observed': 2, 'stable': 3, 'uncertain': 4, 'gain': 5, 'loss': 6,
             'persistent_exposure': 7, 'retained': 8, 'redegraded': 9}
    classes = np.zeros(grid.shape, dtype=np.uint8)
    classes[area > 0] = codes['unknown']
    classes[common] = codes['observed' if count == 1 else 'stable']
    if count >= 2:
        classes[(raw_gain | raw_loss) & ~(gain | loss)] = codes['uncertain']
        for name, mask in [('gain', gain), ('loss', loss), ('persistent_exposure', persistent),
                           ('retained', retained), ('redegraded', redegraded)]:
            classes[mask] = codes[name]
    lookup = np.array([None, *codes], dtype=object)
    patches = []
    for name in ('gain', 'loss', 'persistent_exposure', 'retained', 'redegraded'):
        groups, _ = label(classes == codes[name])
        if groups.max() == 0:
            continue
        totals = np.bincount(groups.ravel(), weights=area.ravel())
        for polygon, group in shapes(groups, mask=groups > 0, transform=grid.affine):
            patches.append({'type': 'Feature', 'geometry': transform_geom(grid.crs, WGS84, polygon),
                            'properties': {'category': name, 'area_ha': float(totals[int(group)]),
                                           'pixel_footprint': True, 'plot_clipped_area': True}})
    return (lookup[classes].tolist(), patches, delta, gain, loss, persistent, initial, retained, redegraded)


def _platform(scene):
    return scene.platform.lower().replace('sentinel-2', 's2')


def _same_pass(left, right):
    if left.item_id == right.item_id or left.mirror_id == right.item_id or right.mirror_id == left.item_id:
        return True
    if left.overpass_key and left.overpass_key == right.overpass_key:
        return True
    platform = _platform(left)
    lag = abs((left.time - right.time).total_seconds())
    return platform == _platform(right) and (lag == 0 or (platform.startswith('s2') and
            left.tile is not None and left.tile == right.tile and lag <= 120))


def _mosaic(group, plot, geometry, grids, parameters, thresholds):
    anchor = max((scene.primary_band for scene in group), key=lambda band: band.native_m)
    grid = _grid(geometry, anchor, grids)
    optional = _optional_grids(group, geometry, grids)
    contributions = []
    for scene in group:
        applicable = {name: target for name, target in optional.items()
                      if all(band in scene.bands for band in OPTIONAL_INDICES[name])}
        maps, valid, land, water, reasons = _arrays(scene, grid, applicable, parameters)
        contributions.append((_hectares(grid.area_ha, land), scene, maps, valid, land, water, reasons))
    contributions.sort(key=lambda item: (item[0], -item[1].primary_band.native_m), reverse=True)
    valid = np.zeros(grid.shape, dtype=bool)
    land = np.zeros(grid.shape, dtype=bool)
    water = np.zeros(grid.shape, dtype=bool)
    reasons = np.zeros(grid.shape, dtype=np.uint8)
    maps = {}
    sources = []
    for _, scene, indices, scene_valid, scene_land, scene_water, scene_reasons in contributions:
        fill = scene_valid & ~valid
        reasons_mask = fill | ((reasons == 0) & (scene_reasons != 0))
        reasons[reasons_mask] = scene_reasons[reasons_mask]
        land |= fill & scene_land
        water |= fill & scene_water
        valid |= fill
        for name, (target, data) in indices.items():
            if name not in maps:
                maps[name] = target, np.full(target.shape, np.nan)
            _, merged = maps[name]
            allowed = fill if name not in optional else np.ones(target.shape, dtype=bool)
            use = allowed & np.isfinite(data) & ~np.isfinite(merged)
            merged[use] = data[use]
        sources.append({'scene_id': scene.id, 'item_id': scene.item_id, 'source': scene.source,
                        'acquired_utc': scene.time.isoformat().replace('+00:00', 'Z'),
                        'crop_bbox_wgs84': scene.bbox, 'crop_sha256': scene.crop_sha256,
                        'land_contribution_ha': _hectares(grid.area_ha, fill & scene_land),
                        'band_sha256': {name: band.sha256 for name, band in scene.bands.items()}})
    row = _describe(contributions[0][1], plot, grid, maps, valid, land, water, reasons, parameters, thresholds)
    row['provenance']['mosaic'] = True
    row['provenance']['contributing_scenes'] = sources
    return row, maps, reasons


def compare_plot(root, plot, scenes, *, calibration=None):
    """Compare 1–3 chronological scenes on common land support, with WGS84 maps."""
    scenes = list(scenes)
    if not 1 <= len(scenes) <= 3:
        raise ValueError('请选择 1 至 3 次卫星观测')
    selected = [_scene(root, source) for source in scenes]
    if any(_same_pass(scene, other) for index, scene in enumerate(selected) for other in selected[:index]):
        raise ValueError('同一次过境仅计一次，请选择不同过境')
    if any(after.time < before.time for before, after in zip(selected, selected[1:])):
        raise ValueError('请选择按采集时刻排序的场景')
    if len({scene.family for scene in selected}) != 1:
        raise ValueError('Sentinel-2 原生产品与 HLS 需经过本地同步验证后才可做差')
    parameters, thresholds = _settings(plot, calibration)
    geometry = _plot_geometry(plot)
    cache = {}
    anchor = max((scene.primary_band for scene in selected), key=lambda band: band.native_m)
    grid = _grid(geometry, anchor, cache, max_cells=MAX_MAP_CELLS)
    if thresholds['min_patch_ha'] is None:
        thresholds['min_patch_ha'] = grid.resolution ** 2 / 10_000
    results = [_observation(scene, plot, geometry, grid, cache, parameters, thresholds) for scene in selected]
    observations, indices, flags = zip(*results)
    fvc_maps = [maps['fvc'][1] for maps in indices]
    area = grid.area_ha
    common = (area > 0) & np.all(np.isfinite(fvc_maps), axis=0)
    planned = float(area.sum())
    comparable = _hectares(area, common)
    count = len(selected)
    has_pair = count >= 2 and comparable > 0
    has_triple = count == 3 and comparable > 0
    categories, patches, delta, gain, loss, exposed, initial, retained, redegraded = _classes(
        fvc_maps, common, grid, thresholds)
    for patch in patches:
        props = patch['properties']
        supporting = observations[1:] if props['category'] == 'redegraded' else observations
        if props['category'] in ('redegraded', 'persistent_exposure', 'retained'):
            props.update(first_observed_utc=supporting[0]['datetime'], last_observed_utc=supporting[-1]['datetime'],
                         supporting_observations=len(supporting))
    gain_ha = _hectares(area, gain) if has_pair else None
    loss_ha = _hectares(area, loss) if has_pair else None
    initial_ha = _hectares(area, initial) if has_triple else None
    retained_ha = _hectares(area, retained) if has_triple else None
    status = 'no_valid' if not comparable else 'partial' if comparable < planned * QUALITY_THRESHOLD else 'accepted'
    warnings = []
    if parameters['mode'] == 'assumed':
        warnings.append('覆盖度使用假设端点；面积与转换均为待核验估算。')
    if len({_platform(scene) for scene in selected}) > 1:
        warnings.append('所选场景来自不同平台；尚未提供当地近同期平台偏差估计。')
    if count > 1 and len({scene.time.astimezone(UTC_PLUS_8).month for scene in selected}) > 1:
        warnings.append('所选时刻跨月；物候与光照差异可能影响变化判读。')
    layer_maps = {name: [_matrix(grid, maps[name][1]) for maps in indices]
                  for name in ('ndvi', 'savi', 'evi2', 'fvc')}
    layer_maps['delta_fvc_pp'] = _matrix(grid, delta) if count >= 2 else None
    supplemental = []
    for maps in indices:
        supplemental.append({name: {**_geography(target), 'values': _matrix(target, values)}
                             for name, (target, values) in maps.items() if name in ('ndre', 'bsi')})
    return {
        'plot_id': plot['id'], 'boundary_version': plot.get('version'), 'processing_version': PROCESSING_VERSION,
        'calibration': parameters, 'thresholds': thresholds, 'observations': list(observations),
        'metrics': {'planned_ha': planned, 'common_valid_ha': comparable, 'missing_ha': max(0., planned - comparable),
                    'fvc_before_pct': _mean(fvc_maps[0], area, common) if count >= 2 else None,
                    'fvc_after_pct': _mean(fvc_maps[-1], area, common),
                    'delta_fvc_pp': _mean(delta, area, common) if count >= 2 else None,
                    'gain_ha': gain_ha, 'new_revegetation_ha': gain_ha, 'loss_ha': loss_ha,
                    'net_gain_ha': gain_ha - loss_ha if has_pair else None,
                    'persistent_exposure_ha': _hectares(area, exposed) if has_pair else None,
                    'initial_gain_ha': initial_ha, 'retained_ha': retained_ha,
                    'retention_rate_pct': (100 * retained_ha / initial_ha) if initial_ha else None,
                    'redegraded_ha': _hectares(area, redegraded) if has_triple else None},
        'quality': {'status': status, 'common_valid_fraction': comparable / planned if planned else 0.,
                    'quality_threshold': QUALITY_THRESHOLD, 'warnings': warnings},
        'map': {**_geography(grid), 'layers': layer_maps, 'values': layer_maps['fvc'][-1], 'categories': categories,
                'mask': common.tolist(), 'legend': LEGEND, 'observation_maps': supplemental,
                'quality_masks': [_matrix(grid, reasons) for reasons in flags], 'quality_legend': QUALITY_LEGEND,
                'area_ha': _matrix(grid, area, decimals=8),
                'geometry': geometry},
        'patches': {'type': 'FeatureCollection', 'features': patches},
    }


def plot_series(root, plot, scenes, *, calibration=None, pixel_sink=None):
    """Return timestamped observations with native-grid statistics; optionally persist maps."""
    parameters, thresholds = _settings(plot, calibration)
    geometry = _plot_geometry(plot)
    grids = {}
    geographies = {}
    selected = sorted((_scene(root, path) for path in scenes), key=lambda scene: scene.time)
    groups = []
    for scene in selected:
        matches = [group for group in groups if any(_same_pass(scene, member) for member in group)]
        if matches:
            matches[0].append(scene)
            for other in matches[1:]:
                matches[0].extend(other)
                groups.remove(other)
        else:
            groups.append([scene])
    rows = []
    for group in groups:
        by_product = {}
        for scene in group:
            by_product.setdefault(scene.family, []).append(scene)
        best = None
        for family, members in by_product.items():
            if len(members) == 1:
                scene = members[0]
                grid = _grid(geometry, scene.primary_band, grids)
                row, maps, reasons = _observation(scene, plot, geometry, grid, grids, parameters, thresholds)
            else:
                row, maps, reasons = _mosaic(members, plot, geometry, grids, parameters, thresholds)
            area = row['metrics']['valid_ha']
            score = (area > 0, family == 'sentinel2', area)
            if best is None or score > best[0]:
                best = score, row, maps, reasons
        _, row, maps, reasons = best
        row['provenance']['same_pass_candidates'] = [scene.id for scene in group]
        if pixel_sink is not None:
            layers = {}
            maps['quality'] = (maps['fvc'][0], reasons)
            for name, (target, values) in maps.items():
                if id(target) not in geographies:
                    geographies[id(target)] = _geography(target)
                layers[name] = {**geographies[id(target)], 'values': _matrix(target, values)}
            pixel_sink(row, layers)
        rows.append(row)
    return sorted(rows, key=lambda row: _utc(row['datetime']))
