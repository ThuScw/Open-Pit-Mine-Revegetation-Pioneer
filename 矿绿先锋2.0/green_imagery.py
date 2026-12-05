"""Small georeferenced previews from the source surface reflectance bands."""
from base64 import b64encode
from math import ceil, cos, radians

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import bounds as geometry_bounds, geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT

from greening_pixels import WGS84, _plot_geometry, _scene

MAX_DIMENSION = 480
METERS_PER_DEGREE = 111195
MAX_REFLECTANCE = .38
DISPLAY_GAMMA = 2.2

LABELS = {
    ('red', 'green', 'blue'): '自然色 · 红 / 绿 / 蓝',
    ('nir', 'red', 'green'): '假彩色 · 近红外 / 红 / 绿',
}
MASK_LABELS = {
    'sentinel2': 'SCL 保留植被、裸地和水面。云、阴影、雪、无效分类及缺测透明。',
    'hls': 'Fmask 排除云、云邻域、阴影、冰雪及高气溶胶。水面保留，缺测透明。',
}


def _display_grid(geometry, resolution):
    west, south, east, north = geometry_bounds(geometry)
    width_m = (east - west) * METERS_PER_DEGREE * cos(radians((south + north) / 2))
    height_m = (north - south) * METERS_PER_DEGREE
    pixel_size = max(resolution, width_m / MAX_DIMENSION, height_m / MAX_DIMENSION)
    width = min(MAX_DIMENSION, max(1, ceil(width_m / pixel_size)))
    height = min(MAX_DIMENSION, max(1, ceil(height_m / pixel_size)))
    extent = west, south, east, north
    return extent, width, height, from_bounds(*extent, width, height)


def _sample(band, width, height, transform):
    with rasterio.open(band.path) as source, WarpedVRT(
        source, crs=WGS84, transform=transform, width=width, height=height,
        dtype='float32', src_nodata=band.nodata, nodata=float('nan'), resampling=Resampling.nearest,
    ) as preview:
        values = preview.read(band.index)
    return values


def quicklook(root, scene_path, plot):
    """Return a true/false color PNG clipped to the plot, with display-only QA."""
    scene = _scene(root, scene_path)
    channels = ('red', 'green', 'blue') if 'blue' in scene.bands else ('nir', 'red', 'green')
    label = LABELS[channels]
    if not all(name in scene.bands for name in channels):
        return {'scene_id': scene.id, 'status': 'missing_bands', 'data_url': None,
                'bands': [], 'label': '未提供源影像预览：缺少合成所需波段'}
    geometry = _plot_geometry(plot)
    resolution = max(scene.bands[name].native_m for name in channels)
    extent, width, height, transform = _display_grid(geometry, resolution)
    qa = _sample(scene.quality_band, width, height, transform)
    valid = np.isfinite(qa)
    if scene.family == 'hls':
        flags = np.where(valid, qa, 0).astype(np.uint16)
        valid &= ((flags & 31) == 0) & ((flags & 192) != 192)
    else:
        valid &= np.isin(qa, (4, 5, 6))
    inside = geometry_mask([geometry], out_shape=(height, width), transform=transform, invert=True)
    valid &= inside
    rgb = []
    for name in channels:
        band = scene.bands[name]
        raw = _sample(band, width, height, transform)
        valid &= np.isfinite(raw)
        reflectance = np.nan_to_num(raw * band.scale + band.offset, nan=0)
        intensity = (np.clip(reflectance / MAX_REFLECTANCE, 0, 1) ** (1 / DISPLAY_GAMMA)) * 255
        rgb.append(np.rint(intensity).astype(np.uint8))
    data_url = None
    if valid.any():
        rgba = np.concatenate((np.where(valid, rgb, 0), [valid.astype(np.uint8) * 255]))
        with MemoryFile() as memory:
            with memory.open(driver='PNG', width=width, height=height, count=4,
                             dtype='uint8', crs=WGS84, transform=transform) as output:
                output.write(rgba)
            data_url = 'data:image/png;base64,' + b64encode(memory.read()).decode('ascii')
    return {'scene_id': scene.id, 'status': 'available' if data_url else 'no_valid_pixels',
            'data_url': data_url, 'bands': list(channels), 'label': label, 'crs': 'EPSG:4326',
            'bounds': list(extent), 'width': width, 'height': height, 'resolution_m': resolution,
            'quality_mask': MASK_LABELS[scene.family], 'display_transform':
                f'各期统一反射率显示范围 0–{MAX_REFLECTANCE:g}，γ={DISPLAY_GAMMA:g}；预览裁切到工程范围。',
            'valid_fraction': float(valid.sum() / inside.sum()) if inside.any() else 0}

