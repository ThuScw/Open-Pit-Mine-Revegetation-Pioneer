"""Bounded catalog searches and native-grid crops of Sentinel-2 L2A and HLS v2 COGs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
import hashlib
from http.client import HTTPException
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


CDSE = 'https://stac.dataspace.copernicus.eu/v1'
EARTH_SEARCH = 'https://earth-search.aws.element84.com/v1'
CMR = 'https://cmr.earthdata.nasa.gov/search/granules.umm_json'
PLANETARY = 'https://planetarycomputer.microsoft.com/api'
HLS_MIRROR_HOST = 'hls2euwest.blob.core.windows.net'
PC_S2_HOST = 'sentinel2l2a01.blob.core.windows.net'
S2_COLLECTION = 'sentinel-2-l2a'
S2_ARCHIVE = 'sentinel-2-c1-l2a'
S2_BANDS = {'B02': 'blue', 'B03': 'green', 'B04': 'red', 'B05': 'rededge1',
            'B08': 'nir', 'B8A': 'nir08', 'B11': 'swir16', 'SCL': 'scl'}
HLS_BANDS = {'hls-l30': ('B02', 'B03', 'B04', 'B05', 'B06', 'Fmask'),
             'hls-s30': ('B02', 'B03', 'B04', 'B05', 'B08', 'B8A', 'B11', 'Fmask')}
# The shared source-product parser accepts Level-1C IDs supplied by HLS S30.
S2_ID = re.compile(r'(S2[A-D])_MSIL[12][AC]_(\d{8}T\d{6})_N\d{4}_R(\d{3})_T(\d{2}[A-Z]{3})_\d{8}T\d{6}(?:\.SAFE)?')
HLS_ID = re.compile(r'HLS\.(L30|S30)\.T(\d{2}[A-Z]{3})\.\d{7}T\d{6}\.v2\.0')
ASSET_HOSTS = {
    's2': {'sentinel-cogs.s3.us-west-2.amazonaws.com',
           'e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com'},
    'hls': {'data.lpdaac.earthdatacloud.nasa.gov'},
}
HLS_REDIRECT_HOSTS = {'lp-prod-protected.s3.us-west-2.amazonaws.com',
                      'lp-prod-protected.s3.amazonaws.com'}
MAX_PIXELS = 2_500_000


class SourceError(RuntimeError):
    """The upstream catalog or raster cannot provide a usable result."""


class SourceAuthError(SourceError):
    """A NASA Earthdata token with LP DAAC access is required."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect())


def _checked_url(url, hosts, *, allow_query=False):
    try:
        parts = urlsplit(url)
        valid = (parts.scheme == 'https' and parts.hostname in hosts and
                 parts.port in (None, 443) and parts.username is None and
                 parts.password is None and not parts.fragment and
                 (allow_query or not parts.query))
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise SourceError('卫星目录返回了未经验证的服务地址。')
    return parts


def _json(url, *, missing_ok=False):
    host = urlsplit(url).hostname
    _checked_url(url, {urlsplit(base).hostname for base in (CDSE, EARTH_SEARCH, CMR, PLANETARY)},
                 allow_query=True)
    try:
        request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'Fushun-OPC/2.0'})
        with _OPENER.open(request, timeout=25) as response:
            payload = response.read(12_000_001)
        if len(payload) > 12_000_000:
            raise SourceError('卫星目录响应超出大小限制，请缩短检索时段。')
        return json.loads(payload)
    except HTTPError as exc:
        if exc.code == 404 and missing_ok:
            return {}
        raise SourceError(f'卫星目录 {host} 返回 HTTP {exc.code}。') from None
    except (URLError, OSError, ValueError):
        raise SourceError(f'无法读取卫星目录 {host}，请检查网络后重试。') from None


def _bbox(values):
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        raise ValueError('范围须按西经度、南纬度、东经度、北纬度提交。')
    try:
        w, s, e, n = tuple(round(float(value), 7) for value in values)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('范围坐标须为有效数字。') from None
    if not (-180 <= w < e <= 180 and -80 <= s < n <= 84):
        raise ValueError('范围坐标须在有效的 WGS84 和 UTM 覆盖范围内。')
    if max(e - w, n - s) > .5:
        raise ValueError('一次检索的经纬度跨度最多为 0.5°，请分批处理。')
    return (w, s, e, n)


def _utc(value, *, end=False):
    try:
        if isinstance(value, str) and len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time.max if end else time.min, timezone.utc)
        result = datetime.fromisoformat(value)
        if result.tzinfo is None:
            raise ValueError
        return result.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        raise ValueError('请输入 YYYY-MM-DD 或带时区的 ISO 8601 时间。') from None


def _iso(value):
    return value.isoformat().replace('+00:00', 'Z')


def _stac(base, collection=S2_COLLECTION, **parameters):
    url = base + '/search?' + urlencode({'collections': collection, **parameters})
    return _json(url).get('features', [])


def _id_parts(product_id):
    match = S2_ID.fullmatch(product_id)
    if not match:
        return None
    satellite, stamp, orbit, tile = match.groups()
    datatake_utc = _iso(datetime.strptime(stamp, '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc))
    return {'platform': 'sentinel-2' + satellite[-1].lower(), 'tile': tile,
            'orbit': int(orbit), 'datatake_utc': datatake_utc,
            'overpass_key': f'{satellite}:R{orbit}:{stamp}'}


def _utc_catalog(value):
    return _iso(_utc(value)) if value else None


def _s2_scene(product, mirror=None):
    scene_id = product['id']
    identity = _id_parts(scene_id)
    if not identity:
        raise SourceError('Copernicus 场景标识无法解析。')
    acquisition = product['properties']['datetime']
    assets = {}
    mirror_id = None
    mirror_collection = S2_COLLECTION
    offset_applied = None
    if mirror:
        mirror_id = mirror['id']
        mirror_collection = mirror.get('collection', S2_COLLECTION)
        offset_applied = mirror['properties'].get('earthsearch:boa_offset_applied')
        acquisition = mirror['properties']['datetime']
        for band, key in S2_BANDS.items():
            asset = mirror.get('assets', {}).get(key, {})
            href = asset.get('href', '')
            try:
                path = _checked_url(href, ASSET_HOSTS['s2']).path
            except SourceError:
                continue
            if not path.endswith(f'/{mirror_id}/{band}.tif'):
                continue
            extras = (asset.get('raster:bands') or [{}])[0]
            scale = extras.get('scale', 1 if band == 'SCL' else .0001)
            # Earth Search v1 emits the SAFE offset in some COG assets already shifted at ingest.
            offset = extras.get('offset', 0) if band != 'SCL' and offset_applied is not True else 0
            assets[band] = {'href': href, 'scale': scale,
                            'catalog_offset': extras.get('offset', 0),
                            'offset': offset,
                            'nodata': extras.get('nodata', 0),
                            'native_pixel_m': 10 if band in ('B02', 'B03', 'B04', 'B08') else 20}
    result = {'id': scene_id, 'source': 's2', 'platform_family': 'sentinel-2',
              **identity, 'sensor': 'MSI', 'collection': S2_COLLECTION,
              'datetime': _utc_catalog(acquisition), 'acquired_utc': _utc_catalog(acquisition),
              'catalog_datetime': _utc_catalog(product['properties'].get('datetime')),
              'catalog_published_utc': _utc_catalog(product['properties'].get('published')),
              'product_generation_time': _utc_catalog(product['properties'].get('processing:datetime')),
              'cloud_cover': product['properties'].get('eo:cloud_cover'),
              'bbox': product.get('bbox'), 'footprint': product.get('geometry'),
              'catalog': f'{CDSE}/collections/{S2_COLLECTION}/items/{quote(scene_id)}',
              'asset_catalog': (f'{EARTH_SEARCH}/collections/{mirror_collection}/items/{quote(mirror_id)}'
                                if mirror_id else None),
              'asset_item_id': mirror_id, 'boa_offset_applied': offset_applied,
              'reflectance_source': 'Earth Search COG digital numbers and BOA offset metadata',
              'native_pixel_m': 10, 'qa_band': 'SCL', 'assets': assets}
    result['available'] = len(assets) == len(S2_BANDS)
    return result


def _s2_discover(bbox, start, end, limit):
    bounds = ','.join(map(str, bbox))
    query_size = min(100, limit * 3)
    products = _stac(CDSE, bbox=bounds, datetime=f'{_iso(start)}/{_iso(end)}',
                     limit=query_size, sortby='-datetime')
    if not products:
        return []
    # Copernicus uses datatake start while Earth Search reports tile sensing time.
    cog_start = start - timedelta(minutes=45)
    cog_end = end + timedelta(minutes=45)
    by_product = _s2_mirrors(products, bounds, cog_start, cog_end, min(100, query_size + 12))
    return [_s2_scene(f, by_product.get(f['id'])) for f in products if _id_parts(f['id'])]


def _s2_mirrors(products, bounds, lower, upper, limit):
    options = {'bbox': bounds, 'datetime': f'{_iso(lower)}/{_iso(upper)}', 'limit': limit}

    def product_index(items):
        return {f['properties'].get('s2:product_uri', '').removesuffix('.SAFE'): f
                for f in items if f.get('assets', {}).get('red', {}).get('href', '').startswith('https://')}

    mirrors = product_index(_stac(EARTH_SEARCH, **options))
    if any(p['id'] not in mirrors for p in products):
        archive = product_index(_stac(EARTH_SEARCH, S2_ARCHIVE, **options))
        mirrors = {**archive, **mirrors}
    return mirrors


def _hls_cmr(source, **parameters):
    name = 'HLS' + source[4:].upper()
    options = {'provider': 'LPCLOUD', 'short_name': name, 'version': '2.0', **parameters}
    return _json(CMR + '?' + urlencode(options)).get('items', [])


def _hls_scene(source, entry):
    umm = entry['umm']
    scene_id = umm['GranuleUR']
    match = HLS_ID.fullmatch(scene_id)
    if not match or source != 'hls-' + match[1].lower():
        raise SourceError('HLS 场景标识与产品类型不符。')
    time_range = umm['TemporalExtent']['RangeDateTime']
    acquired = _utc_catalog(time_range['BeginningDateTime'])
    attributes = {a['Name']: a['Values'] for a in umm.get('AdditionalAttributes', [])}
    platform = umm['Platforms'][0]['ShortName'].lower()
    geometry = umm['SpatialExtent']['HorizontalSpatialDomain']['Geometry']
    rings = [[[p['Longitude'], p['Latitude']] for p in polygon['Boundary']['Points']]
             for polygon in geometry.get('GPolygons', [])]
    bbox = None
    if rings:
        lons, lats = zip(*(point for ring in rings for point in ring))
        bbox = [min(lons), min(lats), max(lons), max(lats)]
    footprint = {'type': 'MultiPolygon', 'coordinates': [[ring] for ring in rings]} if rings else None
    product_ids = attributes.get('PRODUCT_URI', attributes.get('LANDSAT_PRODUCT_ID', []))
    orbit, datatake_utc = None, None
    s2_product = _id_parts(product_ids[0]) if source == 'hls-s30' and product_ids else None
    if s2_product:
        orbit, datatake_utc = s2_product['orbit'], s2_product['datatake_utc']
        overpass = s2_product['overpass_key']
    else:
        wrs_path = re.match(r'L[A-Z]\d{2}_L1\w{2}_(\d{3})\d{3}_', product_ids[0]) if product_ids else None
        orbit = int(wrs_path[1]) if wrs_path else None
        overpass = (f'{platform}:WRS{orbit}:{acquired[:10]}' if wrs_path
                    else f'{platform}:{acquired}')
    qa = 'Fmask'
    assets = {}
    urls = {urlsplit(item['URL']).path.rsplit('/', 1)[-1]: item['URL']
            for item in umm.get('RelatedUrls', []) if item.get('Type') == 'GET DATA'}
    for band in HLS_BANDS[source]:
        href = urls.get(f'{scene_id}.{band}.tif')
        if href is None:
            continue
        path = _checked_url(href, ASSET_HOSTS['hls']).path
        if not path.startswith('/lp-prod-protected/HLS') or not path.endswith(f'/{scene_id}/{scene_id}.{band}.tif'):
            raise SourceError('HLS 波段不在 LP DAAC 影像目录中。')
        assets[band] = {'href': href, 'scale': 1 if band == qa else float(attributes.get('REF_SCALE_FACTOR', [.0001])[0]),
                        'offset': 0 if band == qa else float(attributes.get('ADD_OFFSET', [0])[0]),
                        'nodata': int(attributes.get('QA_FILLVALUE' if band == qa else 'FILLVALUE',
                                                     [255 if band == qa else -9999])[0]),
                        'native_pixel_m': 30}
    return {'id': scene_id, 'source': source, 'platform': platform,
            'platform_family': 'sentinel-2' if source == 'hls-s30' else 'landsat',
            'sensor': 'MSI' if source == 'hls-s30' else 'OLI', 'tile': match[2],
            'orbit': orbit, 'overpass_key': overpass, 'datatake_utc': datatake_utc,
            'product_ids': product_ids, 'datetime': acquired, 'acquired_utc': acquired,
            'acquired_end_utc': _utc_catalog(time_range.get('EndingDateTime')),
            'source_sensing_times': attributes.get('SENSING_TIME', []),
            'catalog_revision_utc': _utc_catalog(entry['meta'].get('revision-date')),
            'hls_processing_utc': _utc_catalog(next(iter(attributes.get('HLS_PROCESSING_TIME', [])), None)),
            'cloud_cover': float(attributes['CLOUD_COVERAGE'][0]) if 'CLOUD_COVERAGE' in attributes else None,
            'bbox': bbox, 'footprint': footprint, 'native_pixel_m': 30, 'qa_band': qa,
            'collection': 'HLS' + match[1] + ' v2.0',
            'catalog': 'https://cmr.earthdata.nasa.gov/search/concepts/' + quote(entry['meta']['concept-id']) + '.umm_json',
            'available': len(assets) == len(HLS_BANDS[source]), 'assets': assets,
            'requires_earthdata': True, 'anonymous_mirror': True}


def discover(source, bbox, start, end, limit=20):
    """Search actual catalog records. Dates are inclusive UTC calendar days."""
    bounds, lower, upper = _bbox(bbox), _utc(start), _utc(end, end=True)
    if not (datetime(1972, 1, 1, tzinfo=timezone.utc) <= lower <= upper and
            upper - lower <= timedelta(days=3661)):
        raise ValueError('时间范围须顺序正确，跨度须在十年以内。')
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
        raise ValueError('单次检索返回数量须为 1–50 景。')
    if source == 's2':
        rows = _s2_discover(bounds, lower, upper, limit)
    elif source in HLS_BANDS:
        found = _hls_cmr(source, bounding_box=','.join(map(str, bounds)),
                         temporal=f'{_iso(lower)},{_iso(upper)}', page_size=min(100, limit * 2),
                         **{'sort_key[]': '-start_date'})
        rows = [_hls_scene(source, item) for item in found]
    else:
        raise ValueError('卫星来源须为 s2、hls-l30 或 hls-s30。')
    unique = {}
    # Keep adjacent tiles of the same overpass available for independent area crops.
    for row in sorted(rows, key=lambda r: (r['available'], r['datetime'], r['id']), reverse=True):
        unique.setdefault((row['overpass_key'], row['tile']), row)
    return sorted(unique.values(), key=lambda r: (r['datetime'], r['id']), reverse=True)[:limit]


def _lookup(source, scene_id):
    if source == 's2' and _id_parts(scene_id) and '_MSIL2A_' in scene_id and not scene_id.endswith('.SAFE'):
        product = _json(f'{CDSE}/collections/{S2_COLLECTION}/items/{quote(scene_id)}', missing_ok=True)
        if product:
            date_time = _utc(product['properties']['datetime'])
            lower = date_time - timedelta(minutes=45)
            upper = date_time + timedelta(minutes=45)
            # Limit by the actual product footprint and match the exact SAFE ID.
            mirrors = _s2_mirrors([product], ','.join(map(str, product['bbox'])), lower, upper, 100)
            return _s2_scene(product, mirrors.get(scene_id))
    elif source in HLS_BANDS and HLS_ID.fullmatch(scene_id) and source == 'hls-' + scene_id[4:7].lower():
        matches = _hls_cmr(source, granule_ur=scene_id, page_size=2)
        match = next((m for m in matches if m['umm'].get('GranuleUR') == scene_id), None)
        if match:
            return _hls_scene(source, match)
    else:
        raise ValueError('卫星产品类型或场景标识无效。')
    raise ValueError('未找到指定卫星场景。')


def _hls_mirror(scene):
    collection = 'hls2-' + scene['source'][4:]
    catalog = f'{PLANETARY}/stac/v1/collections/{collection}/items/{quote(scene["id"])}'
    item = _json(catalog, missing_ok=True)
    if item.get('id') != scene['id'] or item.get('collection') != collection:
        raise SourceAuthError('公开 HLS 镜像暂无该场景；可通过服务环境的 EARTHDATA_TOKEN 连接 NASA 原站。')
    assets = {}
    for band, original in scene['assets'].items():
        href = item.get('assets', {}).get(band, {}).get('href', '')
        path = _checked_url(href, {HLS_MIRROR_HOST}).path
        if not path.startswith('/hls2/') or not path.endswith(f'/{scene["id"]}/{scene["id"]}.{band}.tif'):
            raise SourceError('公开 HLS 镜像返回了不匹配的波段。')
        assets[band] = {**original, 'href': href, 'authoritative_href': original['href']}
    signed_query = _json(f'{PLANETARY}/sas/v1/token/{collection}').get('token')
    if not isinstance(signed_query, str) or not re.fullmatch(r'[a-zA-Z0-9%&=._~+:/@-]{20,8192}', signed_query):
        raise SourceError('无法取得公开 HLS 镜像临时访问签名。')
    return {**scene, 'assets': assets, 'asset_catalog': catalog,
            'requires_earthdata': False, 'asset_provider': 'Microsoft Planetary Computer'}, signed_query


class _RangeFile(io.RawIOBase):
    """Seekable range reader for Rasterio's opener, bounded per remote band."""

    block_size = 128 * 1024
    budget = 32 * 1024**2
    max_requests = 144

    def __init__(self, href, token=None):
        super().__init__()
        self.href, self.token = href, token
        self.pos, self.received, self.requests = 0, 0, 0
        self.size, self.failure = None, None
        self.cache = {0: self._fetch(0, self.block_size - 1)}

    def _fetch(self, start, stop):
        if self.requests >= self.max_requests or self.received + stop - start + 1 > self.budget:
            raise SourceError('单波段裁剪超出下载限制，请缩小范围。')
        self.requests += 1
        headers = {'Range': f'bytes={start}-{stop}', 'Accept-Encoding': 'identity',
                   'User-Agent': 'Fushun-OPC/2.0'}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        try:
            try:
                response = _OPENER.open(Request(self.href, headers=headers), timeout=20)
            except HTTPError as exc:
                with exc:
                    status = exc.code
                    redirect = exc.headers.get('Location')
                if self.token and status in (401, 403):
                    raise SourceAuthError('Earthdata 未授权 LP DAAC 数据访问，请检查账号授权或更新令牌。')
                if self.token and status in (301, 302, 303, 307, 308) and redirect:
                    url = urljoin(self.href, redirect)
                    if urlsplit(url).hostname == 'urs.earthdata.nasa.gov':
                        raise SourceAuthError('Earthdata 未授权 LP DAAC 数据访问，请检查账号授权或更新令牌。')
                    _checked_url(url, HLS_REDIRECT_HOSTS, allow_query=True)
                    headers.pop('Authorization')
                    response = _OPENER.open(Request(url, headers=headers), timeout=20)
                else:
                    if status == 416:
                        raise SourceError('上游波段返回了无效的影像字节范围。')
                    raise SourceError(f'上游波段返回 HTTP {status}。')
            with response:
                match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
                if response.status != 206 or not match:
                    raise SourceError('上游波段未提供安全的 HTTP Range 读取。')
                first, last, size = map(int, match.groups())
                if first != start or last != min(stop, size - 1) or (self.size and self.size != size):
                    raise SourceError('上游波段的字节范围与请求不符。')
                payload = response.read(last - first + 2)
                if len(payload) != last - first + 1:
                    raise SourceError('上游波段下载不完整，请重试。')
                etag = response.headers.get('ETag')
                if self.size and self.etag and self.etag != etag:
                    raise SourceError('上游波段在裁剪过程中发生变化，请重试。')
                self.size, self.etag = size, etag
                self.received += len(payload)
                return payload
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if self.token and status in (401, 403):
                raise SourceAuthError('Earthdata 未授权 LP DAAC 数据访问，请检查账号授权或更新令牌。') from None
            raise SourceError(f'无法读取上游波段（HTTP {status}）。') from None
        except (OSError, HTTPException, ValueError):
            raise SourceError('无法读取上游波段，请检查网络后重试。') from None

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        anchor = {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence]
        if anchor + offset < 0:
            raise ValueError('Negative seek offset')
        self.pos = anchor + offset
        return self.pos

    def read(self, n=-1):
        end = self.size if n < 0 else min(self.size, self.pos + n)
        if end - self.pos > self.budget:
            self.failure = SourceError('单次波段读取超出下载限制，请缩小范围。')
            raise self.failure
        pieces = []
        try:
            if end - self.pos >= self.block_size and self.pos // self.block_size not in self.cache:
                payload = self._fetch(self.pos, end - 1)
                self.pos = end
                return payload
            while self.pos < end:
                index, offset = divmod(self.pos, self.block_size)
                if index not in self.cache:
                    start = index * self.block_size
                    self.cache[index] = self._fetch(start, min(self.size, start + self.block_size) - 1)
                block = self.cache[index][offset:offset + end - self.pos]
                pieces.append(block)
                self.pos += len(block)
        except SourceError as exc:
            self.failure = exc
            raise
        return b''.join(pieces)

    def readinto(self, buffer):
        contents = self.read(len(buffer))
        buffer[:len(contents)] = contents
        return len(contents)


def _sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _crop_band(directory, band, asset, bounds, token, signed_query, *, tiles=None, pc_s2=False):
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds

    href = asset['href']
    hosts = {PC_S2_HOST if pc_s2 else HLS_MIRROR_HOST} if signed_query else ASSET_HOSTS['hls' if token else 's2']
    _checked_url(href, hosts)
    reader = (tiles or _RangeFile)(href + '?' + signed_query if signed_query else href, token)

    def opener(path, mode='rb'):
        if path != 'source.tif' or mode not in ('r', 'rb'):
            raise FileNotFoundError(path)
        reader.seek(0)
        return reader

    native = asset['native_pixel_m']
    nodata = asset['nodata']
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR'):
            with (reader.dataset(bounds, native) if tiles else rasterio.open('source.tif', opener=opener)) as source:
                if (source.crs is None or not source.crs.is_projected or not source.transform.is_rectilinear or
                        source.crs.linear_units_factor[1] != 1 or
                        not math.isclose(abs(source.transform.a), native) or
                        not math.isclose(abs(source.transform.e), native)):
                    raise SourceError(f'{band} 网格或分辨率与目录不符。')
                # Leave a 20/30 m buffer for quality masking along the requested boundary.
                bb = transform_bounds('EPSG:4326', source.crs, *bounds, densify_pts=21)
                left, bottom, right, top = bb
                pad = max(20, native)
                requested = from_bounds(left - pad, bottom - pad, right + pad, top + pad, source.transform)
                x0 = max(0, math.floor(requested.col_off))
                y0 = max(0, math.floor(requested.row_off))
                x1 = min(source.width, math.ceil(requested.col_off + requested.width))
                y1 = min(source.height, math.ceil(requested.row_off + requested.height))
                if x1 <= x0 or y1 <= y0:
                    raise ValueError('所选范围与影像网格无交集。')
                if (x1 - x0) * (y1 - y0) > MAX_PIXELS:
                    raise ValueError('裁剪范围超过 250 万像元，请缩小范围。')
                window = Window(x0, y0, x1 - x0, y1 - y0)
                values = source.read(1, window=window)
                transform, crs = source.window_transform(window), source.crs
                source_nodata = source.nodata
    except rasterio.errors.RasterioError:
        raise reader.failure or SourceError(f'{band} 上游波段无法读取为 GeoTIFF。') from None
    if source_nodata is not None and source_nodata != nodata:
        raise SourceError(f'{band} 波段无效值与目录元数据不符。')
    if not tiles and not np.any(values != nodata):
        raise ValueError(f'所选范围在 {band} 波段中无有效数据。')
    target = directory / f'{band}.tif'
    with rasterio.open(target, 'w', driver='GTiff', height=values.shape[0], width=values.shape[1],
                       count=1, dtype=values.dtype, crs=crs, transform=transform, nodata=nodata,
                       tiled=True, compress='deflate') as output:
        output.write(values, 1)
        output.set_band_description(1, band)
        output.scales = (asset['scale'],)
        output.offsets = (asset['offset'],)
    return band, {**asset, 'file': target.name, 'sha256': _sha(target), 'raw_dtype': str(values.dtype),
                  'crs': crs.to_string(), 'width': values.shape[1], 'height': values.shape[0],
                  'transform': list(transform)[:6], 'source_etag': reader.etag,
                  'source_bytes_read': reader.received}


def _stack(directory, source, bands):
    """A single-grid TIFF for viewers and the older four-band Sentinel-2 reader."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    nir = {'s2': 'B08', 'hls-l30': 'B05', 'hls-s30': 'B8A'}[source]
    qa = 'SCL' if source == 's2' else 'Fmask'
    order = {'B04': 'red', 'B03': 'green', nir: 'nir', qa: qa.lower()}
    order.update((band, band) for band in bands if band not in order)
    with rasterio.open(directory / 'B04.tif') as red:
        grid = red.profile.copy()
    grid.update(count=len(order))
    with rasterio.open(directory / 'scene.tif', 'w', **grid) as target:
        for index, (band, label) in enumerate(order.items(), 1):
            with rasterio.open(directory / bands[band]['file']) as original:
                reproject(source=rasterio.band(original, 1), destination=rasterio.band(target, index),
                          src_nodata=original.nodata, dst_nodata=original.nodata, resampling=Resampling.nearest)
            target.set_band_description(index, label)
            target.update_tags(index, source_band=band, native_pixel_m=bands[band]['native_pixel_m'],
                               nodata=bands[band]['nodata'])
        target.scales = tuple(bands[band]['scale'] for band in order)
        target.offsets = tuple(bands[band]['offset'] for band in order)
    return order


def _read_inventory(root, file, *, verify=False):
    metadata = json.loads(file.read_text(encoding='utf-8'))
    directory = file.parent
    bands = metadata['bands']
    expected = {directory / f'{band}.tif': info['sha256'] for band, info in bands.items()}
    # Campaign checkouts ship native grids. Only an explicit import or
    # publication needs the legacy single-grid stack, never a page view.
    stack = directory / 'scene.tif'
    if verify and not stack.exists() and metadata.get('source') == 's2' and set(bands) == set(S2_BANDS):
        import tempfile
        with tempfile.TemporaryDirectory(dir=directory) as stage:
            stage = Path(stage)
            for band, info in bands.items():
                if info['file'] != band + '.tif':
                    raise ValueError('无效波段路径')
                shutil.copyfile(directory / info['file'], stage / info['file'])
            _stack(stage, 's2', bands)
            if _sha(stage / 'scene.tif') != metadata['crop_sha256']:
                raise ValueError('重建影像与原始堆栈校验值不一致。')
            (stage / 'scene.tif').replace(stack)
    expected[stack] = metadata['crop_sha256']
    if not all(path.is_file() and (not verify or _sha(path) == checksum)
               for path, checksum in expected.items()):
        raise ValueError('导入影像文件缺失或校验失败。')
    return {**metadata, 'manifest': file.relative_to(root).as_posix(),
            'tif': (directory / 'scene.tif').relative_to(root).as_posix()}


def list_imported(root, *, skip_products=()):
    """Return complete local imports, with root-relative paths for the app."""
    root = Path(root)
    rows = []
    for file in (root / 'data' / 'imported').glob('*/scene.json'):
        if file.parent.name.startswith('.') or file.parent.name.split('--')[0] in skip_products:
            continue
        try:
            rows.append(_read_inventory(root, file))
        except (OSError, ValueError, KeyError):
            continue
    return sorted(rows, key=lambda r: (r['datetime'], r['scene_id']), reverse=True)


def _write_import(temporary, selected, source, scene_id, import_id, bounds, bands):
    order = _stack(temporary, source, bands)
    metadata = {key: value for key, value in selected.items() if key != 'assets'}
    metadata.update({'schema_version': 1, 'item_id': scene_id, 'scene_id': import_id,
                     'import_id': import_id, 'bbox_wgs84': bounds, 'bands': bands,
                     'downloaded_utc': _iso(datetime.now(timezone.utc)),
                     'crop_sha256': _sha(temporary / 'scene.tif'),
                     'crop_crs': bands['B04']['crs'], 'pixel_m': bands['B04']['native_pixel_m'],
                     'stack_bands': list(order), 'stack_resampling': 'nearest',
                     'sources': [{'band': label, 'href': bands[band]['href'],
                                  'raster_metadata': [bands[band]]} for band, label in order.items()]})
    manifest = temporary / 'scene.json'
    manifest.write_text(json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def import_scene(root, source, scene_id, bbox, earthdata_token=None):
    """Import a selected catalog product and clip native bands to the requested extent."""
    if not isinstance(scene_id, str) or not 1 <= len(scene_id) <= 120:
        raise ValueError('无效卫星场景标识。')
    bounds = _bbox(bbox)
    valid_s2 = source == 's2' and _id_parts(scene_id) and '_MSIL2A_' in scene_id and not scene_id.endswith('.SAFE')
    valid_hls = (isinstance(source, str) and source in HLS_BANDS and HLS_ID.fullmatch(scene_id) and
                 source == 'hls-' + scene_id[4:7].lower())
    if not (valid_s2 or valid_hls):
        raise ValueError('卫星产品类型或场景标识无效。')
    key = hashlib.sha256(json.dumps(bounds, separators=(',', ':')).encode('ascii')).hexdigest()[:16]
    import_id = f'{scene_id}--{key}'
    root = Path(root)
    inventory = root / 'data' / 'imported'
    final = inventory / import_id
    if (final / 'scene.json').is_file():
        return _read_inventory(root, final / 'scene.json', verify=True)
    selected = _lookup(source, scene_id)
    if not selected['available']:
        raise SourceError('目录已收录该场景，可按范围下载的完整波段仍缺失。')
    if selected['bbox']:
        w, s, e, n = selected['bbox']
        if bounds[2] <= w or bounds[0] >= e or bounds[3] <= s or bounds[1] >= n:
            raise ValueError('所选范围与场景足迹无交集。')
    token = signed_query = None
    if source in HLS_BANDS:
        token = earthdata_token or os.getenv('EARTHDATA_TOKEN')
        if token:
            if not re.fullmatch(r'[A-Za-z0-9._~+/=-]{20,8192}', token):
                raise SourceAuthError('服务环境中的 EARTHDATA_TOKEN 格式无效。')
            selected['asset_provider'] = 'NASA LP DAAC'
        else:
            selected, signed_query = _hls_mirror(selected)
    inventory.mkdir(parents=True, exist_ok=True)
    # Creating the staging directory here gives the published crop the inventory's ACL.
    temporary = inventory / f'.crop-{uuid4().hex}'
    temporary.mkdir()
    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            tasks = [executor.submit(_crop_band, temporary, band, asset, bounds, token, signed_query)
                     for band, asset in selected['assets'].items()]
            bands = dict(task.result() for task in tasks)
        _write_import(temporary, selected, source, scene_id, import_id, bounds, bands)
        try:
            temporary.rename(final)
        except OSError:
            if not (final / 'scene.json').is_file():
                raise
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return _read_inventory(root, final / 'scene.json', verify=True)
