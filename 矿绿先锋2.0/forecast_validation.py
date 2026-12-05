"""Rolling-origin spatial holdout on the six adjacent Fushun reference grids."""

import argparse
from datetime import date
import math
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory

from product_availability import available_date
from seasonal import eligible_observations, season_summary, shift_months
from verify_v2 import ROOT, DemoAPI, serve_demo, write_report


LEADS = (6, 12)
NATIVE_COLLECTIONS = ('sentinel-2-l2a', 's2')


def _footprint(site):
    points = site['geometry']['coordinates'][0][:-1]
    lon, lat = zip(*points)
    return min(lon), min(lat), max(lon), max(lat)


def _overlaps(left, right):
    return (max(left[0], right[0]) < min(left[2], right[2]) and
            max(left[1], right[1]) < min(left[3], right[3]))


def _distance(left, right):
    lon_a, lat_a = (left[0] + left[2]) / 2, (left[1] + left[3]) / 2
    lon_b, lat_b = (right[0] + right[2]) / 2, (right[1] + right[3]) / 2
    x = math.radians(lon_a - lon_b) * math.cos(math.radians((lat_a + lat_b) / 2))
    y = math.radians(lat_a - lat_b)
    return max(.1, 6371 * math.hypot(x, y))


def _history(rows, origin, lead):
    # The input NDVI has already been quality-gated per acquisition by the raster engine.
    native = [row for row in rows if row.get('collection') in NATIVE_COLLECTIONS and
              (day := available_date(row)) is not None and day <= origin]
    years = {}
    for day, value in eligible_observations(native, origin):
        years.setdefault(day.year, []).append((day, value))
    peaks = {}
    signals = {}
    for year, points in years.items():
        if date(year, 8, 31) <= origin:
            summary = season_summary(year, points)
            if summary['target_supported']:
                peaks[year] = summary
                if lead == 12:
                    signals[year] = summary['peak']
        if lead == 6 and date(year, 10, 31) <= origin:
            autumn = [value for day, value in points if day.month in (9, 10)]
            if autumn:
                signals[year] = median(autumn)
    return peaks, signals


def _weighted(values):
    return sum(value * weight for value, weight in values) / sum(weight for _, weight in values)


def _predict(held_out, peers, target_year, lead):
    origin = shift_months(date(target_year, 8, 31), -lead)
    fit_inputs = []
    center = _footprint(held_out)
    for peer in peers:
        bounds = _footprint(peer)
        if peer['id'] == held_out['id'] or peer.get('kind') != 'reference' or _overlaps(center, bounds):
            continue
        peaks, signals = _history(peer['observations'], origin, lead)
        if len(peaks) < 2:
            continue
        values = {year: report['peak'] for year, report in peaks.items()}
        pairs = [(year, signals[year - 1], value) for year, value in values.items() if year - 1 in signals]
        fit_inputs.append((peer['id'], 1 / _distance(center, bounds), values, signals, pairs))

    if len(fit_inputs) < 2:
        return None
    # Fit a pooled ridge slope on within-grid changes, so distinct grids' mean
    # greenness does not get mistaken for a temporal predictor.
    anomalies = []
    signal_centers = {}
    for peer_id, _, _, _, pairs in fit_inputs:
        if len(pairs) >= 2:
            x_mean = mean(x for _, x, _ in pairs)
            y_mean = mean(y for _, _, y in pairs)
            anomalies.extend((year, x - x_mean, y - y_mean) for year, x, y in pairs)
            signal_centers[peer_id] = x_mean
    slope = None
    if len(anomalies) >= 4 and len({year for year, _, _ in anomalies}) >= 2:
        slope = sum(x * y for _, x, y in anomalies) / (.02 + sum(x * x for _, x, _ in anomalies))

    model = []
    medians = []
    persistence = []
    for peer_id, weight, peaks, signals, _ in fit_inputs:
        model_value = _weighted([(peak, 2 if year >= target_year - 2 else 1) for year, peak in peaks.items()])
        if slope is not None and peer_id in signal_centers and target_year - 1 in signals:
            model_value += slope * (signals[target_year - 1] - signal_centers[peer_id])
        model.append((model_value, weight))
        medians.append(median(peaks.values()))
        if target_year - 1 in peaks:
            persistence.append((peaks[target_year - 1], weight))
    return {
        'origin': origin.isoformat(), 'prediction': min(1., max(-1., _weighted(model))),
        'median_baseline': median(medians),
        'last_year_baseline': _weighted(persistence) if len(persistence) >= 2 else None,
        'training_sites': [peer_id for peer_id, *_ in fit_inputs],
        'training_years': sorted({year for _, _, peaks, _, _ in fit_inputs for year in peaks}),
        'training_site_year_samples': sum(len(peaks) for _, _, peaks, _, _ in fit_inputs),
        'signal_pairs': len(anomalies), 'ridge_slope': slope,
    }


def _lagging(items):
    count = math.ceil(len(items) / 3)
    ordered = sorted(items.items(), key=lambda entry: (entry[1], entry[0]))
    threshold = ordered[count - 1][1]
    return [site_id for site_id, value in ordered if value <= threshold + 1e-10]


def _ranking(year, rows):
    predicted = {row['site_id']: row['prediction'] for row in rows}
    actual = {row['site_id']: row['actual_peak_ndvi'] for row in rows}
    if len(actual) < 2:
        return None
    predicted_low = _lagging(predicted)
    actual_low = _lagging(actual)
    return {
        'year': year, 'comparable_site_count': len(actual),
        'predicted_order': sorted(predicted, key=lambda key: (predicted[key], key)),
        'actual_order': sorted(actual, key=lambda key: (actual[key], key)),
        'predicted_lagging': predicted_low, 'actual_lagging': actual_low,
        'hits': sorted(set(predicted_low) & set(actual_low)),
        'misses': sorted(set(actual_low) - set(predicted_low)),
        'false_alerts': sorted(set(predicted_low) - set(actual_low)),
    }


def transfer_backtest(sites, as_of):
    cutoff = date.fromisoformat(as_of)
    references = sorted((site for site in sites if site.get('kind') == 'reference'), key=lambda site: site['id'])
    if len({site['id'] for site in references}) != len(references):
        raise ValueError('预测回放的参考区编号重复')
    acquired_years = {date.fromisoformat(row['date']).year for site in references for row in site['observations']
                      if row.get('collection') in NATIVE_COLLECTIONS}
    target_years = sorted(year for year in acquired_years if date(year, 8, 31) <= cutoff)
    predictions = {(lead, year, site['id']): _predict(site, references, year, lead)
                   for lead in LEADS for year in target_years for site in references}
    # Join the evaluation labels after computing all folds without them.
    observed = {site['id']: _history(site['observations'], cutoff, 12)[0] for site in references}
    results = []
    for lead in LEADS:
        evaluated = []
        ranking = []
        insufficient_for_ranking = []
        no_model = 0
        no_truth = 0
        for year in target_years:
            year_rows = []
            for site in references:
                prediction = predictions[lead, year, site['id']]
                truth = observed[site['id']].get(year)
                if prediction is None:
                    no_model += 1
                elif truth is None:
                    no_truth += 1
                else:
                    year_rows.append({'site_id': site['id'], 'target_year': year, **prediction,
                                      'actual_peak_ndvi': truth['peak'], 'actual_peak_date': truth['peak_date'],
                                      'actual_summer_observed_days': truth['summer_days']})
            evaluated.extend(year_rows)
            result = _ranking(year, year_rows)
            if result is not None:
                ranking.append(result)
            else:
                insufficient_for_ranking.append({'year': year, 'comparable_site_count': len(year_rows)})

        persistence_rows = [row for row in evaluated if row['last_year_baseline'] is not None]
        hits = sum(len(row['hits']) for row in ranking)
        misses = sum(len(row['misses']) for row in ranking)
        false_alerts = sum(len(row['false_alerts']) for row in ranking)
        years = sorted({row['target_year'] for row in evaluated})
        results.append({
            'months': lead, 'evaluated_site_years': len(evaluated), 'independent_year_count': len(years), 'years': years,
            'no_model_site_years': no_model, 'no_truth_site_years': no_truth,
            'mae': mean(abs(row['prediction'] - row['actual_peak_ndvi']) for row in evaluated) if evaluated else None,
            'median_baseline_mae': mean(abs(row['median_baseline'] - row['actual_peak_ndvi'])
                                        for row in evaluated) if evaluated else None,
            'last_year_baseline_site_years': len(persistence_rows),
            'last_year_baseline_mae': mean(abs(row['last_year_baseline'] - row['actual_peak_ndvi'])
                                           for row in persistence_rows) if persistence_rows else None,
            'model_mae_on_last_year_subset': mean(abs(row['prediction'] - row['actual_peak_ndvi'])
                                                  for row in persistence_rows) if persistence_rows else None,
            'lagging': {'ranked_years': len(ranking), 'hits': hits, 'misses': misses, 'false_alerts': false_alerts,
                        'precision': hits / (hits + false_alerts) if hits + false_alerts else None,
                        'recall': hits / (hits + misses) if hits + misses else None, 'by_year': ranking,
                        'insufficient_for_ranking': insufficient_for_ranking},
            'folds': evaluated,
        })
    return {
        'as_of': as_of, 'site_count': len(references), 'sites': [{'id': site['id'], 'name': site['name']} for site in references],
        'target': '同一参考区 6—8 月合格 Sentinel-2 NDVI 观测峰值，至少两个夏季月份有观测。',
        'training': '每次只使用其他参考区起报前已完成季节的卫星数据。重叠范围、非参考区和少于两个完整夏季的区不纳入拟合。',
        'availability': '起报截点为北京时间当日结束。场景须已采集，且已知生成和目录入库时间均不晚于该截点。没有可追溯时间的场景不参与。仅有产品生成时间时，该时刻是可得性下界，尚缺历史目录发布快照。',
        'model': '按地块间距离倒数合并参考区近年加权绿度。较早起报用上一夏季观测，较晚起报可用上一秋季观测。满足样本要求时以参考区内中心化信号拟合固定惩罚的岭回归校正。',
        'baselines': '使用其他参考区各自历史中位数的中位数。有至少两个参考区可用时，另列上一年峰值按距离加权结果。',
        'ranking_rule': '每年在同时有实测峰值和预测值的参考区中分别排序。至少有两个可比区才排序，最低三分之一向上取整，边界并列同时纳入。',
        'scope': '六个参考区是同一矿区的相邻研究网格，可能共享环境和边缘混合像元。尚无独立工程的留出结果、经核验的目标覆盖度或现场达标真值。相对落后表示参考区 NDVI 排名。工程达标尚无法据此验证。',
        'results': results,
    }


def load_sites(root=ROOT, as_of=None):
    root = Path(root).resolve()
    with TemporaryDirectory(prefix='mine-green-forecast-') as directory:
        with serve_demo(root, Path(directory)) as port:
            api = DemoAPI(port)
            if as_of is None:
                boundary = api.get('/api/snapshot')['latest_scene']
                latest = date.fromisoformat(boundary)
                as_of = max(latest, date(latest.year, 8, 31)).isoformat()
            plots = [item for item in api.get('/api/boundaries')['features'] if item['properties']['kind'] == 'reference']
            sites = []
            for feature in plots:
                properties = feature['properties']
                observations = api.get('/api/v2/observations', plot_id=properties['id'], as_of=as_of)['observations']
                sites.append({**properties, 'geometry': feature['geometry'], 'observations': observations})
    return sites, as_of


def main():
    parser = argparse.ArgumentParser(description='按参考区留出执行逐年绿度预测回放')
    parser.add_argument('--as-of', metavar='YYYY-MM-DD', help='仅评价截至该日已完成的旺季')
    parser.add_argument('--json', type=Path, metavar='PATH', help='保存逐年逐区回放结果和横向排序统计')
    args = parser.parse_args()
    try:
        sites, as_of = load_sites(as_of=args.as_of)
        result = transfer_backtest(sites, as_of)
        if args.json:
            write_report(args.json, result)
        for line in result['results']:
            print(f'{line["months"]} 个月，{line["evaluated_site_years"]} 个区年样本，'
                  f'{line["independent_year_count"]} 个实测年度，MAE {line["mae"]}，'
                  f'命中 {line["lagging"]["hits"]}，漏检 {line["lagging"]["misses"]}。')
        return 0 if all(row['evaluated_site_years'] for row in result['results']) else 1
    except (OSError, KeyError, ValueError) as error:
        print(f'参考区预测回放失败。{error}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
