"""Validate the three-date patch map against independently interpreted polygons."""

import argparse
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from rasterio.features import shapes
from rasterio.warp import transform_geom

from green_geometry import _library
from greening_pixels import _grid, _scene, _utc, compare_plot


ROOT = Path(__file__).resolve().parent
PROTOCOL = 'greening-map-patches-v1'
CATEGORIES = ('gain', 'loss', 'persistent_exposure', 'redegraded', 'retained')
THRESHOLDS = ('transition_fvc', 'exposure_fvc', 'min_change_pp', 'min_patch_ha')
AREA_TOLERANCE_HA = 1e-8


def _polygons(geometry):
    if not isinstance(geometry, dict) or geometry.get('type') not in ('Polygon', 'MultiPolygon'):
        raise ValueError('核查范围和标注须用 WGS84 Polygon 或 MultiPolygon。')
    coordinates = geometry.get('coordinates')
    parts = [coordinates] if geometry['type'] == 'Polygon' else coordinates
    if not isinstance(parts, (list, tuple)) or not parts:
        raise ValueError('多边形缺少坐标。')
    for part in parts:
        if not isinstance(part, (list, tuple)) or not part:
            raise ValueError('多边形缺少外环。')
        for ring in part:
            if not isinstance(ring, (list, tuple)) or len(ring) < 4:
                raise ValueError('多边形各环须闭合并包含至少四个坐标。')
            for point in ring:
                if (not isinstance(point, (list, tuple)) or len(point) < 2 or
                        not all(isinstance(v, (int, float)) and math.isfinite(v) for v in point[:2])):
                    raise ValueError('多边形坐标须为有限数值。')
            if ring[0][:2] != ring[-1][:2]:
                raise ValueError('多边形各环须闭合并包含至少四个坐标。')
    return parts


class _Geometry:
    """Keep GEOS objects attached to their reentrant context until reporting finishes."""

    def __enter__(self):
        self.lib = _library()
        ptr = ct.c_void_p
        signatures = {
            'GEOSIntersection_r': (ptr, [ptr, ptr, ptr]),
            'GEOSUnion_r': (ptr, [ptr, ptr, ptr]),
            'GEOSDifference_r': (ptr, [ptr, ptr, ptr]),
            'GEOSMakeValid_r': (ptr, [ptr, ptr]),
            'GEOSisValid_r': (ct.c_char, [ptr, ptr]),
            'GEOSArea_r': (ct.c_int, [ptr, ptr, ct.POINTER(ct.c_double)]),
        }
        for name, (result, args) in signatures.items():
            method = getattr(self.lib, name)
            method.restype, method.argtypes = result, args
        self.ctx = self.lib.GEOS_init_r()
        self.reader = self.lib.GEOSWKTReader_create_r(self.ctx)
        self.handles = []
        return self

    def __exit__(self, *exc):
        for value in reversed(self.handles):
            self.lib.GEOSGeom_destroy_r(self.ctx, value)
        self.lib.GEOSWKTReader_destroy_r(self.ctx, self.reader)
        self.lib.GEOS_finish_r(self.ctx)

    def _value(self, value):
        if not value:
            raise ValueError('多边形相交运算失败，请检查范围和标注拓扑。')
        self.handles.append(value)
        return value

    def _read(self, polygons):
        def part(rings):
            return '(' + ','.join('(' + ','.join(f'{x:.15g} {y:.15g}' for x, y, *_ in ring) + ')'
                                  for ring in rings) + ')'

        wkt = ('MULTIPOLYGON (' + ','.join(map(part, polygons)) + ')' if polygons else 'POLYGON EMPTY')
        return self._value(self.lib.GEOSWKTReader_read_r(self.ctx, self.reader, wkt.encode('ascii')))

    def project(self, geometry, crs):
        source = _polygons(geometry)
        if any(not (-180 <= x <= 180 and -90 <= y <= 90) for part in source for ring in part for x, y, *_ in ring):
            raise ValueError('GeoJSON 标注坐标须为经纬度。')
        value = self._read(_polygons(transform_geom('EPSG:4326', crs, geometry)))
        if self.lib.GEOSisValid_r(self.ctx, value) != b'\x01' or self.area(value) == 0:
            raise ValueError('核查范围或标注多边形无效，须修正自相交或零面积对象。')
        return value

    def raster(self, mask, transform):
        data = mask.astype(np.uint8)
        value = self._read([polygon['coordinates']
                            for polygon, _ in shapes(data, mask=mask, transform=transform)])
        # Raster polygons may meet at a single pixel corner.
        if self.lib.GEOSisValid_r(self.ctx, value) != b'\x01':
            value = self._value(self.lib.GEOSMakeValid_r(self.ctx, value))
        return value

    def intersect(self, left, right):
        return self._value(self.lib.GEOSIntersection_r(self.ctx, left, right))

    def union(self, left, right):
        return self._value(self.lib.GEOSUnion_r(self.ctx, left, right))

    def subtract(self, left, right):
        return self._value(self.lib.GEOSDifference_r(self.ctx, left, right))

    def area(self, value):
        result = ct.c_double()
        if not self.lib.GEOSArea_r(self.ctx, value, ct.byref(result)):
            raise ValueError('无法计算核验面积。')
        return result.value / 10_000

def _reference(reference, comparison):
    if (not isinstance(reference, dict) or reference.get('type') != 'FeatureCollection' or
            not isinstance(reference.get('features'), list) or not isinstance(reference.get('properties'), dict)):
        raise ValueError('真值须为带有核验元数据的 GeoJSON FeatureCollection。')
    info = reference['properties']
    if info.get('protocol') != PROTOCOL or info.get('processing_version') != comparison['processing_version']:
        raise ValueError('真值判读协议或地图算法版本与当前核验不符。')
    if (info.get('plot_id') != comparison['plot_id'] or not info.get('boundary_version') or
            str(info['boundary_version']) != str(comparison['boundary_version'])):
        raise ValueError('真值的工程标识或边界版本与所选工程不符。')
    acquired = info.get('acquired_utc')
    if (not isinstance(acquired, list) or len(acquired) != 3 or
            [_utc(value) for value in acquired] != [_utc(row['datetime']) for row in comparison['observations']]):
        raise ValueError('真值须登记与所选三期影像一致的采集时刻。')
    truth_thresholds = info.get('thresholds') or {}
    if not isinstance(truth_thresholds, dict) or any(
        not isinstance(truth_thresholds.get(key), (int, float)) or not math.isclose(
            truth_thresholds[key], comparison['thresholds'][key], rel_tol=0, abs_tol=1e-9) for key in THRESHOLDS
    ):
        raise ValueError('真值应按与像元地图一致的转换、低覆盖、最小变化和斑块面积阈值判读。')
    fields = ('label_version', 'evidence_source', 'interpreter')
    if any(not str(info.get(field) or '').strip() for field in fields) or info.get('reviewed_absences') is not True:
        raise ValueError('请登记标注版本、独立证据、判读者，并确认已检查核查范围内的无斑块区域。')
    declared = info.get('categories')
    if (not isinstance(declared, list) or not declared or any(name not in CATEGORIES for name in declared) or
            len(set(declared)) != len(declared)):
        raise ValueError('真值须声明待核验的地图类别。')
    return info, declared


def _spatial_reference(geo, reference, categories, crs):
    scopes, truth, patches = {}, {}, []
    for feature in reference['features']:
        if (not isinstance(feature, dict) or feature.get('type') != 'Feature' or
                not isinstance(feature.get('properties'), dict)):
            raise ValueError('核验文件中的每个对象须为带属性的 GeoJSON Feature。')
        props = feature['properties']
        zone_id = props.get('zone_id')
        if not isinstance(zone_id, str) or not zone_id.strip():
            raise ValueError('每个核查范围和斑块须标明 zone_id。')
        geometry = geo.project(feature.get('geometry'), crs)
        if props.get('role') == 'scope' and zone_id not in scopes:
            scopes[zone_id] = geometry
        elif props.get('role') == 'truth' and props.get('category') in categories:
            patches.append((zone_id, props['category'], geometry))
        else:
            raise ValueError('请检查范围编号唯一性、对象角色和真值类别。')
    if not scopes:
        raise ValueError('请至少绘制一处独立核查范围，设置 role=scope。')
    scope_values = list(scopes.values())
    for index, area in enumerate(scope_values):
        if any(geo.area(geo.intersect(area, other)) > AREA_TOLERANCE_HA for other in scope_values[:index]):
            raise ValueError('独立核查范围之间不能有面积重叠。')
    for zone_id, category, patch in patches:
        if zone_id not in scopes or (geo.area(patch) - geo.area(geo.intersect(scopes[zone_id], patch)) > AREA_TOLERANCE_HA):
            raise ValueError(f'真值斑块须完整位于其核查范围内（{zone_id}）。')
        for (other_zone, other_category), other in truth.items():
            if (other_zone == zone_id and other_category != category and
                    geo.area(geo.intersect(patch, other)) > AREA_TOLERANCE_HA):
                raise ValueError(f'地图类别互斥，真值的不同类别不能有面积重叠（{zone_id}）。')
        key = zone_id, category
        truth[key] = geo.union(truth[key], patch) if key in truth else patch
    return scopes, truth


def _ratio(n, d):
    return n / d if d > 1e-12 else None


def _summarize(metrics, evaluated):
    hit, miss, false = (metrics[key] for key in ('hit_ha', 'miss_ha', 'false_positive_ha'))
    actual, predicted = hit + miss, hit + false
    return {**metrics, 'truth_ha': actual, 'predicted_ha': predicted, 'net_area_error_ha': predicted - actual,
            'hit_rate': _ratio(hit, actual), 'miss_rate': _ratio(miss, actual),
            'false_discovery_rate': _ratio(false, predicted),
            'false_alarm_rate': _ratio(false, max(false, evaluated - actual)),
            'intersection_over_union': _ratio(hit, hit + miss + false)}


def validate_patches(root, plot, scenes, reference, *, calibration=None):
    """Report exact overlap areas of raster map patches and independent label polygons."""
    scenes = list(scenes)
    if len(scenes) != 3:
        raise ValueError('斑块独立核验须提供三次不同过境，按采集时刻排序。')
    comparison = compare_plot(root, plot, scenes, calibration=calibration)
    info, categories = _reference(reference, comparison)
    outline = comparison['map']['geometry']
    anchor = max((_scene(root, path).primary_band for path in scenes), key=lambda band: band.native_m)
    grid = _grid(outline, anchor, {})
    common = np.asarray(comparison['map']['mask'], dtype=bool)
    mapped = np.asarray(comparison['map']['categories'], dtype=object)
    with _Geometry() as geo:
        project = geo.project(plot['geometry'], grid.crs)
        for exclusion in plot.get('exclusions') or []:
            project = geo.subtract(project, geo.project(exclusion, grid.crs))
        scopes, truth = _spatial_reference(geo, reference, categories, grid.crs)
        valid = geo.raster(common, grid.affine)
        predictions = {category: geo.raster(common & (mapped == category), grid.affine) for category in categories}
        zones = []
        for zone_id, scope in scopes.items():
            surveyed = geo.intersect(scope, project)
            evaluated = geo.intersect(surveyed, valid)
            planned_area, valid_area = geo.area(surveyed), geo.area(evaluated)
            models = {}
            for category in categories:
                reference_patch = truth.get((zone_id, category))
                predicted = geo.intersect(evaluated, predictions[category])
                if reference_patch is None:
                    predicted_area = geo.area(predicted)
                    measures = {'hit_ha': 0., 'miss_ha': 0., 'false_positive_ha': predicted_area,
                                'truth_missing_ha': 0.}
                else:
                    actual = geo.intersect(evaluated, reference_patch)
                    hit = geo.area(geo.intersect(actual, predicted))
                    measures = {'hit_ha': hit, 'miss_ha': max(0., geo.area(actual) - hit),
                                'false_positive_ha': max(0., geo.area(predicted) - hit),
                                'truth_missing_ha': max(0., geo.area(geo.intersect(surveyed, reference_patch)) - geo.area(actual))}
                models[category] = _summarize(measures, valid_area)
            zones.append({'zone_id': zone_id, 'surveyed_ha': planned_area, 'common_valid_ha': valid_area,
                          'missing_ha': max(0., planned_area - valid_area), 'categories': models})
    surveyed_ha = sum(zone['surveyed_ha'] for zone in zones)
    evaluated_ha = sum(zone['common_valid_ha'] for zone in zones)
    if surveyed_ha <= 1e-12:
        raise ValueError('核查范围与工程计划绿化范围没有面积交集。')
    keys = ('hit_ha', 'miss_ha', 'false_positive_ha', 'truth_missing_ha')
    totals = {name: _summarize({key: sum(zone['categories'][name][key] for zone in zones) for key in keys},
                              evaluated_ha) for name in categories}
    return {'protocol': PROTOCOL, 'status': 'evaluated' if evaluated_ha else 'no_common_valid_area',
            'plot_id': comparison['plot_id'], 'boundary_version': comparison['boundary_version'],
            'processing_version': comparison['processing_version'], 'thresholds': comparison['thresholds'],
            'calibration': comparison['calibration'], 'resolution_m': grid.resolution, 'area_crs': grid.crs.to_string(),
            'observations': [{key: evidence[key] for key in ('scene_id', 'datetime', 'crop_sha256', 'provenance')}
                             for evidence in comparison['observations']],
            'label_metadata': info, 'truth_sha256': hashlib.sha256(json.dumps(
                reference, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest(),
            'method': '互斥地图分类像元足迹相交；工程内独立核查范围与三期共同有效陆地区域；排除区和缺测剔除',
            'surveyed_ha': surveyed_ha, 'common_valid_ha': evaluated_ha,
            'missing_ha': max(0., surveyed_ha - evaluated_ha), 'coverage_fraction': evaluated_ha / surveyed_ha,
            'categories': totals, 'zones': zones, 'quality_warnings': comparison['quality']['warnings']}


def main():
    parser = argparse.ArgumentParser(description='根据三期卫星地图和独立判读多边形，核验绿化斑块面积。')
    parser.add_argument('--root', type=Path, default=ROOT, help='相对场景路径的根目录，默认为应用目录。')
    parser.add_argument('--plot', required=True, type=Path, help='工程 GeoJSON Feature 或工程档案 JSON。')
    parser.add_argument('--scene', required=True, action='append', help='按采集时间重复三次，填写 scene.json 或原始裁片。')
    parser.add_argument('--truth', required=True, type=Path, help='独立核验 GeoJSON，包含核查范围和判读斑块。')
    parser.add_argument('--calibration', type=Path, help='可选，与发布地图一致的校准和阈值 JSON。')
    parser.add_argument('--output', type=Path, help='核验 JSON 的保存位置，缺省输出到控制台。')
    args = parser.parse_args()

    def load(path):
        return json.loads(path.read_text(encoding='utf-8-sig'))

    try:
        plot = load(args.plot)
        if plot.get('type') == 'Feature':
            plot = {**plot.get('properties', {}), 'geometry': plot['geometry']}
        if not plot.get('id') or not plot.get('version'):
            raise ValueError('工程文件须包含 id、version 和 geometry。GeoJSON 的 id 与 version 可填入 properties。')
        report = validate_patches(args.root, plot, args.scene, load(args.truth),
                                  calibration=load(args.calibration) if args.calibration else None)
        rendered = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output:
            args.output.write_text(rendered, encoding='utf-8')
        else:
            print(rendered, end='')
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    main()
