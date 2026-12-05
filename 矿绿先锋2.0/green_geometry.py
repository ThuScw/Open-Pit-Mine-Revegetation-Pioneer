"""Validate nested polygons with the GEOS predicates in the shipped GDAL runtime."""
import ctypes
import ctypes.util
import os
from pathlib import Path


def _library():
    from ctypes import c_char, c_char_p, c_void_p
    local = Path(__file__).resolve().parent / "runtime/site-packages/rasterio.libs"
    bundled = list(local.glob("geos_c*.dll")) if os.name == "nt" else []
    if bundled:
        with os.add_dll_directory(str(local)):
            lib = ctypes.CDLL(str(bundled[0]))
    else:
        name = ctypes.util.find_library("geos_c")
        if not name:
            raise ValueError("排除区需要 GEOS，请使用包内运行环境")
        lib = ctypes.CDLL(name)
    signatures = {
        "GEOS_init_r": (c_void_p, []),
        "GEOS_finish_r": (None, [c_void_p]),
        "GEOSWKTReader_create_r": (c_void_p, [c_void_p]),
        "GEOSWKTReader_destroy_r": (None, [c_void_p, c_void_p]),
        "GEOSWKTReader_read_r": (c_void_p, [c_void_p, c_void_p, c_char_p]),
        "GEOSGeom_destroy_r": (None, [c_void_p, c_void_p]),
        "GEOSCovers_r": (c_char, [c_void_p, c_void_p, c_void_p]),
        "GEOSRelatePattern_r": (c_char, [c_void_p, c_void_p, c_void_p, c_char_p])}
    for name, (result, args) in signatures.items():
        func = getattr(lib, name)
        func.restype, func.argtypes = result, args
    return lib


def validate_exclusions(boundary, exclusions):
    if not exclusions:
        return
    lib = _library()
    context = lib.GEOS_init_r()
    reader = lib.GEOSWKTReader_create_r(context)
    polygons = []
    try:
        for item in [boundary, *exclusions]:
            points = ",".join(f"{float(x)} {float(y)}" for x, y in item["coordinates"][0])
            geom = lib.GEOSWKTReader_read_r(context, reader, ("POLYGON ((" + points + "))").encode("ascii"))
            if not geom:
                raise ValueError("排除区坐标无法解析")
            polygons.append(geom)
        for index, area in enumerate(polygons[1:], 1):
            if lib.GEOSCovers_r(context, polygons[0], area) != b"\x01":
                raise ValueError("排除区必须位于地块边界内")
            for other in polygons[1:index]:
                if lib.GEOSRelatePattern_r(context, other, area, b"T********") != b"\x00":
                    raise ValueError("排除区内部不能重叠")
    finally:
        for area in polygons:
            lib.GEOSGeom_destroy_r(context, area)
        lib.GEOSWKTReader_destroy_r(context, reader)
        lib.GEOS_finish_r(context)
