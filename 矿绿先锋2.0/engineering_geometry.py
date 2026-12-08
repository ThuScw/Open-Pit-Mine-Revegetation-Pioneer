"""Horizontal areas of local WGS84 boundaries using the bundled GEOS and PROJ."""
from contextlib import contextmanager
from ctypes import c_char, c_char_p, c_double, c_int, c_void_p, POINTER
from functools import lru_cache
import math

from green_geometry import _library


@lru_cache(maxsize=1)
def library():
    lib = _library()
    signatures = {
        "GEOSisValid_r": (c_char, [c_void_p, c_void_p]),
        "GEOSArea_r": (c_int, [c_void_p, c_void_p, POINTER(c_double)]),
        "GEOSUnion_r": (c_void_p, [c_void_p, c_void_p, c_void_p]),
        "GEOSDifference_r": (c_void_p, [c_void_p, c_void_p, c_void_p]),
        "GEOSIntersection_r": (c_void_p, [c_void_p, c_void_p, c_void_p]),
    }
    for name, (restype, argtypes) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = restype, argtypes
    return lib


def geometry_text(geometry):
    from rasterio.warp import transform

    if not isinstance(geometry, dict) or geometry.get('type') not in {'Point', 'Polygon', 'MultiPolygon'}:
        raise ValueError('请输入 WGS84 GeoJSON Point、Polygon 或 MultiPolygon')

    def validate(points):
        for point in points:
            if (not isinstance(point, list) or len(point) != 2
                    or any(type(n) not in (int, float) or not math.isfinite(n) for n in point)
                    or not (120 <= point[0] < 126 and 38 <= point[1] <= 45)):
                raise ValueError('坐标须为工程所在 UTM 51N 范围内的 WGS84 经、纬度（120—126°E，38—45°N）')
        return points

    def projected(points):
        lon, lat = zip(*validate(points))
        east, north = transform('EPSG:4326', 'EPSG:32651', lon, lat)
        return ['%0.4f %0.4f' % xy for xy in zip(east, north)]

    values = geometry.get('coordinates')
    if geometry['type'] == 'Point':
        return 'POINT (' + projected([values])[0] + ')'
    polygons = [values] if geometry['type'] == 'Polygon' else values
    if not isinstance(polygons, list) or not 1 <= len(polygons) <= 100:
        raise ValueError('边界须包含 1 至 100 个面')
    parts = []
    vertex_count = 0
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise ValueError('多边形至少需要一个外环')
        rings = []
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError('边界每个环至少 4 个坐标且首尾闭合')
            vertex_count += len(ring)
            if vertex_count > 12000:
                raise ValueError('单个边界最多 12000 个坐标')
            rings.append('(' + ','.join(projected(ring)) + ')')
        parts.append('(' + ','.join(rings) + ')')
    return ('POLYGON ' + parts[0] if geometry['type'] == 'Polygon'
            else 'MULTIPOLYGON (' + ','.join(parts) + ')')


class Overlay:
    def __init__(self, lib, context, reader):
        self.lib, self.context, self.reader = lib, context, reader
        self.owned = []

    def keep(self, geom):
        if not geom:
            raise ValueError('空间叠置失败，请核对边界几何')
        self.owned.append(geom)
        return geom

    def parse(self, geometry, area=True):
        geom = self.keep(self.lib.GEOSWKTReader_read_r(self.context, self.reader,
                                                       geometry_text(geometry).encode('ascii')))
        if self.lib.GEOSisValid_r(self.context, geom) != b'\x01' or (area and self.area(geom) <= 0):
            raise ValueError('面积边界须有效且面积大于零，请检查自相交、洞和重叠面')
        return geom

    def area(self, geom):
        if geom is None:
            return 0.0
        area = c_double()
        if self.lib.GEOSArea_r(self.context, geom, area) != 1:
            raise ValueError('面积计量失败')
        return area.value / 10000

    def union(self, geometries):
        combined = None
        for geom in geometries:
            if geom is not None:
                combined = geom if combined is None else self.keep(self.lib.GEOSUnion_r(self.context, combined, geom))
        return combined

    def subtract(self, geom, excluded):
        return (self.keep(self.lib.GEOSDifference_r(self.context, geom, excluded))
                if geom is not None and excluded is not None else geom)

    def intersection(self, first, second):
        return (self.keep(self.lib.GEOSIntersection_r(self.context, first, second))
                if first is not None and second is not None else None)

    def covers(self, parent, child):
        return self.lib.GEOSCovers_r(self.context, parent, child) == b'\x01'


@contextmanager
def overlay():
    lib = library()
    context = lib.GEOS_init_r()
    reader = lib.GEOSWKTReader_create_r(context)
    engine = Overlay(lib, context, reader)
    try:
        yield engine
    finally:
        for geom in reversed(engine.owned):
            lib.GEOSGeom_destroy_r(context, geom)
        lib.GEOSWKTReader_destroy_r(context, reader)
        lib.GEOS_finish_r(context)
