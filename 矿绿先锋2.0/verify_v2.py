"""Offline acceptance of the bundled application, plot, and satellite products."""

import argparse
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import file_digest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
from statistics import mean
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode

from server import App, Handler


ROOT = Path(__file__).resolve().parent
BEIJING = timezone(timedelta(hours=8))
REQUIRED_BANDS = {
    's2': {'B02', 'B04', 'B08', 'B05', 'B8A', 'B11', 'SCL'},
    'hls-l30': {'B02', 'B04', 'B05', 'B06', 'Fmask'},
    'hls-s30': {'B02', 'B04', 'B8A', 'B11', 'Fmask'},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def utc(stamp):
    instant = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    require(instant.utcoffset() is not None, f'采集时刻缺少时区：{stamp}')
    return instant.astimezone(timezone.utc)


def check_digest(path, expected):
    with path.open('rb') as stream:
        actual = file_digest(stream, 'sha256').hexdigest()
    require(expected == actual, f'SHA-256 校验失败：{path.name}')


def check_sources(root):
    source_manifest = read_json(root / 'data/source_manifest.json')
    for name, digest in source_manifest['files'].items():
        check_digest(root / 'data' / name, digest)
    crop_dir = root / source_manifest['raw_crops']
    archive = {}
    files = sorted(crop_dir.glob('*.tif'))
    require(bool(files), f'缺少归档影像：{crop_dir}')
    for path in files:
        info = read_json(path.with_suffix('.json'))
        check_digest(path, info['crop_sha256'])
        require(info['item_id'] not in archive, f'归档场景号重复：{path.stem}')
        require(len(info['sources']) >= 4 and all(band.get('href') for band in info['sources']),
                f'归档原始波段来源缺失：{path.name}')
        utc(info['datetime'])
        archive[info['item_id']] = info
    inventory = {info['scene_id'] for info in read_json(root / 'data/scene_inventory.json')}
    require(inventory <= archive.keys(), '归档清单中存在未交付的裁剪影像')

    imported = {}
    for directory in sorted((root / 'data/imported').iterdir()):
        if not directory.is_dir() or directory.name.startswith('.'):
            continue
        info = read_json(directory / 'scene.json')
        require(info['scene_id'] == directory.name and info['scene_id'] not in imported,
                f'本地场景号与目录不一致：{directory.name}')
        require(info['source'] in REQUIRED_BANDS and REQUIRED_BANDS[info['source']] <= info['bands'].keys(),
                f'已入库产品的必要波段缺失：{directory.name}')
        require(bool(info.get('catalog')) and bool(info.get('overpass_key')), f'缺少产品目录或过境标识：{directory.name}')
        utc(info['acquired_utc'])
        check_digest(directory / 'scene.tif', info['crop_sha256'])
        for name, band in info['bands'].items():
            path = (directory / band['file']).resolve()
            require(path.is_relative_to(directory.resolve()), f'波段路径越出场景目录：{name}')
            require(all(key in band for key in ('scale', 'offset', 'native_pixel_m', 'href')),
                    f'波段处理参数或原始来源缺失：{directory.name}/{name}')
            check_digest(path, band['sha256'])
        imported[info['scene_id']] = info
    counts = {source: sum(row['source'] == source for row in imported.values()) for source in REQUIRED_BANDS}
    require(counts['s2'] >= 2 and counts['hls-l30'] and counts['hls-s30'], '入库产品未覆盖两景 Sentinel-2 和两种 HLS 产品')
    return archive, imported, counts


@contextmanager
def serve_demo(root, state):
    source = root / 'state_presentation/ecology.sqlite3'
    require(source.is_file(), f'找不到演示数据库：{source}')
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original, \
            closing(sqlite3.connect(state / 'ecology.sqlite3')) as copy:
        original.backup(copy)
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.app = App(root=root, state=state)
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


class DemoAPI:
    def __init__(self, port):
        self.port = port
        self.token = self.get('/api/session')['token']

    def request(self, method, route, body=None):
        with closing(HTTPConnection('127.0.0.1', self.port, timeout=120)) as connection:
            headers = {'Accept': 'application/json'}
            if body is not None:
                headers.update({'Content-Type': 'application/json', 'X-Ecology-Token': self.token})
                body = json.dumps(body, allow_nan=False).encode('utf-8')
            connection.request(method, route, body=body, headers=headers)
            response = connection.getresponse()
            result = json.loads(response.read())
            require(response.status == 200, f'{route} 返回 {response.status}：{result.get("error", "未知原因")}')
            return result

    def get(self, route, **query):
        return self.request('GET', route + ('?' + urlencode(query) if query else ''))

    def compare(self, plot_id, ids, **parameters):
        return self.request('POST', '/api/v2/compare', {'plot_id': plot_id, 'scene_ids': ids, **parameters})


def check_times(api, plot, as_of, rows, known):
    by_id = {row['scene_id']: row for row in rows}
    require(len(rows) == len(by_id) and bool(rows), '逐景观测为空或重复')
    for key, row in by_id.items():
        info = known[key]
        captured = utc(info.get('acquired_utc') or info['datetime'])
        require(utc(row['acquired_at']) == captured, f'采集时刻无法追溯：{key}')
        require(datetime.fromisoformat(row['beijing_time']) == captured and
                datetime.fromisoformat(row['beijing_time']).utcoffset() == BEIJING.utcoffset(None),
                f'北京时间不正确：{key}')
        require(row['crop_sha256'] == info['crop_sha256'] and row['processing_version'], f'逐景哈希或算法版本缺失：{key}')
    captured_day = rows[-1]['date']
    midnight = datetime.combine(date.fromisoformat(captured_day), datetime.min.time(), BEIJING)
    results = {}
    for hours in (6, 1):
        bundle = api.get('/api/v2/observations', plot_id=plot['id'], as_of=as_of, hours=hours, day=captured_day)
        bins = bundle['bins']
        require(len(bins) == 24 // hours, f'{hours} 小时窗口数量不正确')
        for i, bucket in enumerate(bins):
            start = midnight + timedelta(hours=i * hours)
            end = start + timedelta(hours=hours)
            expected = [r for r in rows if start <= utc(r['acquired_at']) < end]
            require(datetime.fromisoformat(bucket['start']) == start and datetime.fromisoformat(bucket['end']) == end
                    and bucket['observations'] == [r['scene_id'] for r in expected]
                    and bucket['count'] == len(expected)
                    and bucket['valid_count'] == sum(r['ndvi'] is not None for r in expected),
                    f'{hours} 小时窗口未保留实际观测与空窗')
        empty = sum(not bucket['count'] for bucket in bins)
        require(0 < empty < len(bins), f'{hours} 小时验收日期应同时包含有观测和无观测窗口')
        results[str(hours)] = {'windows': len(bins), 'empty': empty}
    return {'date_beijing': captured_day, 'observations': len(rows), 'unfilled_windows': results}


def polygon_area(geometry, target_crs):
    from rasterio.warp import transform

    area = 0.
    for index, ring in enumerate(geometry['coordinates']):
        x, y = transform('EPSG:4326', target_crs, *zip(*ring))
        points = [(a - x[0], b - y[0]) for a, b in zip(x, y)]
        enclosed = abs(sum(a * d - c * b for (a, b), (c, d) in zip(points, points[1:]))) / 2
        area += enclosed if index == 0 else -enclosed
    return area / 10_000


def check_map(value, plot, scene_ids, *, resolution):
    import numpy as np

    metrics, grid = value['metrics'], value['map']
    require(value['plot_id'] == plot['id'] and value['boundary_version'] == plot['version'] and
            [row['scene_id'] for row in value['observations']] == scene_ids, '比较结果与选择的场景或边界不同')
    require(value['calibration']['mode'] == 'assumed', '演示覆盖度须标记假设端点')
    require(grid['crs'] == 'EPSG:4326' and grid['resolution_m'] == resolution, '格网坐标系或面积尺度有误')
    expected_shape = (grid['height'], grid['width'])
    require(np.shape(grid['corners']) == (grid['height'] + 1, grid['width'] + 1, 2), '像元经纬度角点不完整')
    west, south, east, north = grid['bounds']
    require(-180 <= west < east <= 180 and -90 <= south < north <= 90, '经纬度范围无效')
    clipped = np.asarray(grid['area_ha'], dtype=float)
    fvc = np.asarray(grid['layers']['fvc'], dtype=float)
    mask = np.asarray(grid['mask'], dtype=bool)
    require(clipped.shape == mask.shape == expected_shape and fvc.shape == (len(scene_ids), *expected_shape),
            '覆盖度、可比掩膜与空间权重未对齐')
    require(np.array_equal(mask, np.isfinite(clipped) & np.all(np.isfinite(fvc), axis=0)),
            '共同有效区包含至少一期缺测的像元')
    require(np.all((fvc[np.isfinite(fvc)] >= 0) & (fvc[np.isfinite(fvc)] <= 100)), '覆盖度超出 0–100%')
    planned = polygon_area(grid['geometry'], grid['source_crs'])
    require(planned > 0 and math.isclose(metrics['planned_ha'], planned, abs_tol=.0001)
            and math.isclose(float(np.nansum(clipped)), planned, abs_tol=.0001), '计划面积与边界或像元权重不一致')
    common = float(clipped[mask].sum())
    require(math.isclose(metrics['common_valid_ha'], common, abs_tol=.0001) and
            math.isclose(metrics['missing_ha'] + metrics['common_valid_ha'], planned, abs_tol=.0001),
            '共同有效面积或缺测面积核算有误')
    categories = np.asarray(grid['categories'], dtype=object)
    require(np.array_equal(categories == 'unknown', np.isfinite(clipped) & ~mask), '缺测像元被着色为观测或变化')
    for row, reasons in zip(value['observations'], grid['quality_masks'], strict=True):
        require(np.shape(reasons) == expected_shape and
                math.isclose(sum(row['quality']['area_by_code_ha'].values()), planned, abs_tol=.0001), '质量掩膜未覆盖计划范围')

    if len(scene_ids) >= 2:
        delta = np.asarray(grid['layers']['delta_fvc_pp'], dtype=float)
        require(np.array_equal(np.isfinite(delta), mask), '覆盖度变化图包含不可比像元')
        if common:
            expected_delta = float(np.average((fvc[-1] - fvc[0])[mask], weights=clipped[mask]))
            require(math.isclose(metrics['delta_fvc_pp'], expected_delta, abs_tol=.00015), '覆盖变化与像元加权结果不一致')
            require(math.isclose(metrics['net_gain_ha'], metrics['gain_ha'] - metrics['loss_ha'], abs_tol=.0001),
                    '新增、损失与净面积不一致')
    return {name: metrics[name] for name in ('planned_ha', 'common_valid_ha', 'missing_ha', 'fvc_before_pct',
                                           'fvc_after_pct', 'delta_fvc_pp', 'gain_ha', 'loss_ha',
                                           'retention_rate_pct')}


def choose_archive(rows, archive):
    by_year = {}
    for row in rows:
        if row['scene_id'] not in archive or row['ndvi'] is None:
            continue
        day = date.fromisoformat(row['date'])
        if day.month in (6, 7, 8):
            by_year.setdefault(day.year, []).append(row)
    require(len(by_year) >= 3, '演示地块缺少三个有可比夏季观测的归档年度')
    selected = []
    for year in sorted(by_year)[-3:]:
        middle = date(year, 7, 11)
        selected.append(min(by_year[year], key=lambda r: abs((date.fromisoformat(r['date']) - middle).days))['scene_id'])
    return selected


def check_products(api, plot, series, archive, imported, root):
    rows = series['observations']
    available = {scene['scene_id'] for scene in series['scenes']}
    by_id = {row['scene_id']: row for row in rows}
    product_results = {}
    ids = choose_archive(rows, archive)
    archive_map = api.compare(plot['id'], ids)
    result = check_map(archive_map, plot, ids, resolution=20)
    require(result['common_valid_ha'] > 0 and result['gain_ha'] >= 0 and result['loss_ha'] >= 0,
            '归档三期比较没有可比像元')
    require(result['retention_rate_pct'] is None or 0 <= result['retention_rate_pct'] <= 100, '三期复绿保持率超出范围')
    product_results['archive'] = {'scenes': ids, 'resolution_m': 20,
                                  'transition_fvc': archive_map['thresholds']['transition_fvc'], **result}

    native = [row for row in rows if row['scene_id'] in imported and imported[row['scene_id']]['source'] == 's2'
              and row['metrics']['indices'].get('ndre', {}).get('valid_ha', 0) > 0
              and row['metrics']['indices'].get('bsi', {}).get('valid_ha', 0) > 0]
    require(len(native) >= 2, '演示范围内未找到两景包含有效 NDRE 和 BSI 的已入库影像')
    ids = [row['scene_id'] for row in native[-2:]]
    native_map = api.compare(plot['id'], ids, threshold=.55)
    result = check_map(native_map, plot, ids, resolution=10)
    require(result['common_valid_ha'] > 0 and native_map['thresholds']['transition_source'] == 'user'
            and native_map['thresholds']['target_fvc'] == plot['target_fvc'], '原生影像无共同观测或工程目标被试算判据改写')
    for row, layers in zip(native_map['observations'], native_map['map']['observation_maps'], strict=True):
        for index in ('ndre', 'bsi'):
            require(layers[index]['resolution_m'] == 20 and row['metrics']['indices'][index]['valid_ha'] > 0,
                    f'{index.upper()} 的有效观测或原生网格缺失')
        for band in ('red', 'blue', 'nir', 'rededge', 'narrow_nir', 'swir'):
            require(row['provenance']['bands'][band]['sha256'], f'原生波段来源校验值缺失：{band}')
    check_original_scl(native_map, imported, root)
    product_results['sentinel2_native'] = {'scenes': ids, 'resolution_m': 10, 'ndre_bsi_resolution_m': 20,
                                           'transition_fvc': native_map['thresholds']['transition_fvc'], **result}

    for family in ('hls-l30', 'hls-s30'):
        candidates = [key for key, info in imported.items() if info['source'] == family and key in available]
        require(bool(candidates), f'演示范围内没有入库的 {family} 产品')
        key = max(candidates, key=lambda candidate: (by_id.get(candidate, {}).get('metrics', {}).get('valid_ha', 0),
                                                      utc(imported[candidate]['acquired_utc'])))
        hls_map = api.compare(plot['id'], [key])
        result = check_map(hls_map, plot, [key], resolution=30)
        observation = hls_map['observations'][0]
        require(observation['quality']['mask_type'] == 'FMASK' and 'bsi' in observation['metrics']['indices'],
                f'{family} 缺少 Fmask 质量层或 BSI 结果')
        product_results[family] = {'scenes': [key], 'resolution_m': 30,
                                   'quality_status': observation['quality']['status'], **result}
    require(any(product_results[source]['common_valid_ha'] > 0 for source in ('hls-l30', 'hls-s30')),
            '演示范围内两种 HLS 产品均无有效像元')
    clear_landsat = [r['scene_id'] for r in rows if r['scene_id'] in imported
                     and imported[r['scene_id']]['source'] == 'hls-l30'
                     and r['quality']['status'] == 'accepted']
    if len(clear_landsat) >= 2:
        ids = clear_landsat[-2:]
        comparison = api.compare(plot['id'], ids)
        metrics = check_map(comparison, plot, ids, resolution=30)
        require(metrics['common_valid_ha'] > 0, '两期 Landsat 观测无共同有效面积')
        product_results['landsat_pair'] = {'scenes': ids, 'resolution_m': 30, **metrics}
    cloud_example = next((k for k,v in imported.items() if k in available and
                          v.get('id') == 'HLS.S30.T51TWG.2025227T023611.v2.0'), None)
    if cloud_example:
        result = api.compare(plot['id'], [cloud_example])
        metrics = check_map(result, plot, [cloud_example], resolution=30)
        require(result['quality']['status'] == 'no_valid' and metrics['fvc_after_pct'] is None,
                '已知云遮 S30 场景产生了地块覆盖度')
        product_results['cloud_example'] = {'scenes': [cloud_example], **metrics}
    return product_results


def check_original_scl(comparison, imported, root):
    """Independently sample the native SCL at the centers of all compared valid pixels."""
    import numpy as np
    import rasterio
    from rasterio.transform import rowcol
    from rasterio.warp import transform

    grid = comparison['map']
    corners = np.array(grid['corners'])
    centers = (corners[:-1, :-1] + corners[:-1, 1:] + corners[1:, :-1] + corners[1:, 1:]) / 4
    centers = centers[np.array(grid['mask'], dtype=bool)]
    for scene in comparison['selected_scenes']:
        key = scene['scene_id']
        info = imported[key]
        path = root / 'data/imported' / key / info['bands']['SCL']['file']
        with rasterio.open(path) as source:
            xs, ys = transform('EPSG:4326', source.crs, centers[:, 0], centers[:, 1])
            rows, cols = rowcol(source.transform, xs, ys)
            codes = source.read(1)[rows, cols]
        require(np.isin(codes, [4, 5]).all(), f'共同有效区域中出现原始 SCL 云、阴影或其他无效分类：{key}')


def check_outlook(api, plot, as_of):
    response = api.get('/api/v2/outlook', plot_id=plot['id'], as_of=as_of)
    require(response['series_family'] == 'Sentinel-2 L2A', '年度回测未限定一致的光学产品族')
    require({item['months'] for item in response['forecast']} == {6, 12} and
            {item['months'] for item in response['backtests']} == {6, 12}, '半年或一年展望记录缺失')
    summaries = []
    for result in response['backtests']:
        runs = result['runs']
        require(result['n'] == len(runs) and result['years'] == [row['target_year'] for row in runs],
                '年度回测独立样本数或样本年份不一致')
        for row in runs:
            origin, target = date.fromisoformat(row['origin']), date.fromisoformat(row['target_date'])
            require(origin < target <= date.fromisoformat(as_of) and
                    (target.year - origin.year) * 12 + target.month - origin.month == result['months'],
                    '起报日期、目标年度或提前量与年度回测不一致')
            require(all(date(year, 8, 31) <= origin and year < target.year for year in row['training_years']),
                    '年度回测使用了起报之后的训练年份')
        if runs:
            persistence_runs = [row for row in runs if row['last_year'] is not None]
            expected = {
                'mae': mean(abs(row['actual'] - row['estimate']) for row in runs),
                'baseline_mae': mean(abs(row['actual'] - row['historical_median']) for row in runs),
                'coverage': mean(row['lower'] <= row['actual'] <= row['upper'] for row in runs),
                'width': mean(row['upper'] - row['lower'] for row in runs),
            }
            require(all(math.isclose(result[key], metric) for key, metric in expected.items()), '年度回测指标无法按单次结果复算')
            require(result['last_year_n'] == len(persistence_runs), '去年同期基线样本数不一致')
            if persistence_runs:
                require(math.isclose(result['last_year_mae'], mean(abs(row['actual'] - row['last_year'])
                        for row in persistence_runs)), '去年同期基线误差无法按单次结果复算')
        else:
            require(all(result[key] is None for key in ('mae', 'baseline_mae', 'coverage', 'width')), '空回测样本生成了统计值')
        summaries.append({key: result[key] for key in ('months', 'years', 'n', 'mae', 'baseline_mae',
                                                        'last_year_mae', 'coverage', 'width')})
    return {'plot_id': plot['id'], 'plot_name': plot['name'], 'as_of': as_of, 'backtests': summaries}


def precompute_series(api, plots, state, root, as_of):
    cache_destination = root / 'data/validated_series'
    destination_paths = []
    pending = []
    for plot in plots:
        bundle = api.get('/api/v2/observations', plot_id=plot['id'], as_of=as_of)
        require(bool(bundle['observations']), f'参考或演示地块没有可缓存观测：{plot["name"]}')
        filename = bundle['cache_key'] + '.json'
        target = cache_destination / filename
        destination_paths.append({'plot_id': plot['id'], 'file': target.relative_to(root).as_posix()})
        if not target.is_file():
            saved = state / 'greening_cache' / filename
            require(saved.is_file(), f'未生成地块缓存：{plot["name"]}')
            pending.append((saved, target))
    cache_destination.mkdir(parents=True, exist_ok=True)
    for source, target in pending:
        with NamedTemporaryFile(dir=cache_destination, delete=False) as temp:
            staged = Path(temp.name)
        try:
            shutil.copyfile(source, staged)
            os.replace(staged, target)
        finally:
            staged.unlink(missing_ok=True)
    return {'plots': destination_paths, 'written': len({target for _, target in pending})}


def verify(root=ROOT, *, precompute=False):
    root = Path(root).resolve()
    report = {'schema_version': 1, 'project_version': '2.0.0', 'passed': False, 'checks': []}

    @contextmanager
    def check(title):
        item = {'name': title}
        report['checks'].append(item)
        try:
            yield item
        except Exception as error:
            item.update(status='failed', error=str(error) or type(error).__name__)
            raise
        else:
            item['status'] = 'passed'

    try:
        with check('本地归档和入库产品完整性') as item:
            archive, imported, counts = check_sources(root)
            item.update(archive_scenes=len(archive), imported_scenes=len(imported), by_source=counts)
        with TemporaryDirectory(prefix='mine-green-acceptance-') as directory:
            state = Path(directory)
            with serve_demo(root, state) as port:
                api = DemoAPI(port)
                with check('演示数据库与离线接口') as item:
                    plots = [f['properties'] for f in api.get('/api/boundaries')['features']]
                    demo = next((plot for plot in plots if plot['name'] == '西北坡面演示地块'), None)
                    references = [plot for plot in plots if plot['kind'] == 'reference']
                    require(demo is not None and bool(references), '演示数据库缺少西北坡面地块或历史观测区')
                    known = {**archive, **imported}
                    latest = max(utc(record.get('acquired_utc') or record['datetime']).astimezone(BEIJING).date()
                                 for record in known.values())
                    as_of = max(latest, date(latest.year, 8, 31)).isoformat()
                    series = api.get('/api/v2/observations', plot_id=demo['id'], as_of=as_of)
                    item.update(plot_id=demo['id'], reference_plots=len(references), as_of=as_of)
                with check('逐景时间与北京时间窗口') as item:
                    item.update(check_times(api, demo, as_of, series['observations'], known))
                with check('空间面积、质量掩膜与多波段对比') as item:
                    item['products'] = check_products(api, demo, series, archive, imported, root)
                with check('半年及一年滚动回测') as item:
                    item['demo'] = check_outlook(api, demo, as_of)
                    for reference in references:
                        result = check_outlook(api, reference, as_of)
                        if all(test['n'] for test in result['backtests']):
                            item['reference'] = result
                            break
                    require('reference' in item, '参考区在两个提前量下均缺少可复核的历史回测')
                if precompute:
                    with check('预计算演示地块和参考区时序') as item:
                        item.update(precompute_series(api, [demo, *references], state, root, as_of))
    except Exception as error:
        if not report['checks'] or report['checks'][-1]['status'] == 'passed':
            report['checks'].append({'name': '离线验收运行', 'status': 'failed',
                                     'error': str(error) or type(error).__name__})
        return report
    report['passed'] = True
    return report


def write_report(path, report):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description='使用随包运行环境对矿绿先锋 2.0 执行离线验收')
    parser.add_argument('--json', type=Path, metavar='PATH', help='保存验收报告到指定 JSON 文件')
    parser.add_argument('--precompute', action='store_true', help='通过验收后发布演示地块和参考时序缓存')
    args = parser.parse_args()
    print('正在检查矿绿先锋 2.0 本地数据和演示接口。', flush=True)
    report = verify(precompute=args.precompute)
    for item in report['checks']:
        if item['status'] == 'passed':
            print(f'通过  {item["name"]}')
        else:
            print(f'失败  {item["name"]}。{item["error"]}')
    if args.json:
        try:
            write_report(args.json, report)
        except OSError as error:
            print(f'验收报告写入失败。{error}')
            return 1
        print(f'验收报告已保存到 {args.json.resolve()}')
    print('离线验收通过。' if report['passed'] else '离线验收未通过。')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
