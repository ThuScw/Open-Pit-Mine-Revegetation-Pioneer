"""West Pit spectral candidates, evaluator observations, and design-based validation."""

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from functools import lru_cache
import json
import math
import random
from secrets import randbits
from uuid import uuid4

from inspection_assets import CONCORDANCE, Geometry, METHOD, digest, read_json


STRATA = ('alert', 'no_alert')
PUBLIC_STRATA = {'alert': 'candidate', 'no_alert': 'no_candidate'}
SAMPLE_PROTOCOL = 'west-pit-observed-grid-block-validation-v2'
REVIEW_TYPES = {'observe': '补充观测', 'field_check': '现场复核', 'revisit': '复访'}
REVIEW_STATES = {'awaiting_evidence': '待补证据', 'observed': '已补充观测',
                 'field_checked': '已现场复核', 'revisited': '已复访', 'historical_evidence': '历史现场证据'}
REVIEW_RESULTS = {'observed_change': '观察到候选变化', 'not_observed': '未观察到候选变化', 'uncertain': '证据不足'}


def only(body, *keys):
    if body.keys() - set(keys):
        raise ValueError('请按评估记录字段提交。')


def public_strata(values):
    return {label: values.get(key, values.get(label, 0)) for key, label in PUBLIC_STRATA.items()}


def mode(app):
    return 'demo' if app.state.name in ('state_demo', 'state_presentation') else 'work'


def now():
    return datetime.now(timezone.utc).isoformat()


def pack(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def required(body, key, limit=1500):
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'请填写有效字段 {key}')
    return value.strip()


def finite(value, lower=0., upper=10_000.):
    if isinstance(value, bool) or value is None:
        raise ValueError('请输入有效数值。')
    value = float(value)
    if not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError(f'数值应在 {lower} 至 {upper} 之间。')
    return value


def day(body, key):
    return date.fromisoformat(required(body, key, 10)).isoformat()


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS inspection22 (
      id TEXT PRIMARY KEY, kind TEXT NOT NULL, scope_id TEXT NOT NULL, source_id TEXT,
      version INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(kind, scope_id, source_id))''')


def rows(db, kind, scope=None):
    result = db.execute('SELECT body FROM inspection22 WHERE kind=? AND (? IS NULL OR scope_id=?) ORDER BY rowid',
                        (kind, scope, scope))
    return [json.loads(row['body']) for row in result]


def get_row(db, kind, identifier):
    row = db.execute('SELECT body FROM inspection22 WHERE kind=? AND id=?', (kind, identifier)).fetchone()
    if row is None:
        raise ValueError('评估记录不存在或不在当前工作区。')
    return json.loads(row['body'])


def insert(db, kind, scope, source, record):
    db.execute('INSERT INTO inspection22 VALUES (?,?,?,?,?,?)',
               (record['id'], kind, scope, source, record['version'], pack(record)))
    return record


def change(db, entry, body):
    if type(body.get('version')) is not int or body['version'] != entry['version']:
        raise RuntimeError('评估记录已更新，请刷新后重试。')
    entry['version'] += 1
    db.execute('UPDATE inspection22 SET version=?,body=? WHERE id=?', (entry['version'], pack(entry), entry['id']))
    return entry


@lru_cache(maxsize=12)
def _catalog(path, modified):
    return read_json(path)


def assets(app):
    base = app.root / 'data/inspection23'
    path = base / 'catalog.json'
    if not path.is_file():
        return base, {'zones': [], 'periods': [], 'data_version': None, 'method': METHOD}
    return base, _catalog(path, path.stat().st_mtime_ns)


def public_period(row):
    public = {key: value for key, value in row.items() if key not in ('path', 'population_by_stratum')}
    if 'population_by_stratum' in row:
        public['population_by_stratum'] = public_strata(row['population_by_stratum'])
    return public


def public_frame(features):
    return [{**feature, 'properties': {**feature['properties'], 'stratum': PUBLIC_STRATA[feature['properties']['stratum']]}}
            for feature in features]


@lru_cache(maxsize=6)
def _comparison_rows(base, name, modified):
    return read_json(base / name)


def comparison_rows(base, catalog):
    metadata = catalog.get('comparison_index')
    if not metadata:
        return []
    name = metadata['path']
    return _comparison_rows(base, name, (base / name).stat().st_mtime_ns)


def pick_period(base, catalog, period_id, zone_id=None):
    for period in catalog['periods']:
        if period['period_id'] == period_id and (zone_id is None or period['zone_id'] == zone_id):
            return period
    for period in comparison_rows(base, catalog):
        if period['period_id'] == period_id and (zone_id is None or period['zone_id'] == zone_id):
            return period
    raise ValueError('请选择有效的西露天矿分区与对照时段。')


@lru_cache(maxsize=22)
def product(base, filename, modified):
    return read_json(base / filename)


def load_product(base, period):
    if 'path' not in period:
        from inspection_dynamic import reconstruct
        return reconstruct(base, period['period_id'])
    relative = period['path']
    return product(base, relative, (base / relative).stat().st_mtime_ns)


def registered_units(app, zone_id):
    try:
        from engineering23 import handle_get as engineering_get
    except ModuleNotFoundError as exc:
        if exc.name != 'engineering23':
            raise
        return []
    return [row for row in engineering_get(app, 'units', {'zone_id': zone_id})['units']
            if row.get('geometry_stage') == 'as_built' and row.get('geometry')]


def overlap_units(units, catalog, features):
    results = []
    with Geometry() as geo:
        shapes = [(unit, geo.project(unit['geometry'], catalog['crs'])) for unit in units]
        for feature in features:
            properties = feature['properties']
            shape = geo.project(feature['geometry'], catalog['crs']) if shapes else None
            links = []
            for unit, outline in shapes:
                part = geo.intersect(shape, outline)
                area = geo.area(part)
                if area > 1e-7:
                    links.append({'unit_id': unit['id'], 'name': unit.get('name'),
                                  'boundary_source_id': unit.get('boundary_source_id') or unit.get('source_id'),
                                  'geometry_version': digest('unit-boundary', unit['id'], unit['geometry']),
                                  'area_ha': round(area, 7), 'fraction_of_design_patch': round(area / properties['area_ha'], 6),
                                  'geometry': geo.geojson(part, catalog['crs'])})
            links.sort(key=lambda link: (-link['area_ha'], link['unit_id']))
            results.append({**feature, 'properties': {**properties, 'unit_id': links[0]['unit_id'] if len(links) == 1 else None,
                                                      'unit_overlaps': links}})
    return results


def feature_set(app, base, catalog, params):
    period = pick_period(base, catalog, params.get('period_id'), params.get('zone_id'))
    selected = load_product(base, period)
    period = selected.get('period', period)
    units = registered_units(app, period['zone_id'])
    features = overlap_units(units, catalog, selected['features'])
    unit_id = params.get('unit_id')
    unit_summary = None
    if unit_id:
        unit = next((unit for unit in units if unit['id'] == unit_id), None)
        if unit is None:
            raise ValueError('请选择所属分区已登记的竣工小班。')
        zone = next(zone for zone in catalog['zones'] if zone['zone_id'] == period['zone_id'])
        within = []
        for feature in features:
            props = feature['properties']
            overlap = next((row for row in props['unit_overlaps'] if row['unit_id'] == unit_id), None)
            if overlap:
                small = props['route'] == 'field_check' and overlap['area_ha'] < CONCORDANCE['min_patch_ha']
                reasons = [*props['review_reasons'], '小班相交面积低于原规则最小面积'] if small else props['review_reasons']
                within.append({**feature, 'geometry': overlap['geometry'],
                               'properties': {**props, 'zone_patch_area_ha': props['area_ha'], 'area_ha': overlap['area_ha'],
                                              'route': 'observe' if small else props['route'], 'review_reasons': reasons,
                                              'unit_id': unit_id, 'unit_overlaps': [overlap]}})
        with Geometry() as geo:
            whole = geo.project(unit['geometry'], catalog['crs'])
            core = geo.project(zone['geometry'], catalog['crs'])
            unit_ha = geo.area(whole)
            analysis_ha = geo.area(geo.intersect(whole, core))
        sizes = Counter()
        for row in within:
            sizes[row['properties']['category']] += row['properties']['area_ha']
        observed = max(0., analysis_ha - sizes['unsupported'])
        valid = period['status'] == 'available' and analysis_ha > 1e-7
        unit_summary = {'zone_id': period['zone_id'], 'period_id': period['period_id'], 'unit_id': unit_id,
                        'boundary_source_id': unit.get('boundary_source_id') or unit.get('source_id'),
                        'geometry_version': digest('unit-boundary', unit_id, unit['geometry']),
                        'status': 'outside_analysis_scope' if analysis_ha <= 1e-7 else period['status'],
                        'unit_total_ha': round(unit_ha, 7), 'analysis_ha': round(analysis_ha, 7),
                        'out_of_support_ha': round(max(0., unit_ha - analysis_ha), 7),
                        'observed_ha': round(observed, 7), 'unsupported_ha': round(min(analysis_ha, sizes['unsupported']), 7),
                        'increase_candidate_ha': round(sizes['increase'], 7) if valid else None,
                        'decrease_candidate_ha': round(sizes['decrease'], 7) if valid else None,
                        'other_observed_ha': round(max(0., observed - sizes['increase'] - sizes['decrease']), 7) if valid else None,
                        'candidate_count': sum(row['properties']['category'] != 'unsupported' for row in within),
                        'field_priority_count': sum(row['properties']['route'] == 'field_check' for row in within),
                        'followup_observation_count': sum(row['properties']['route'] == 'observe' for row in within)}
        features = within
    return {'type': 'FeatureCollection', 'features': features, 'period': public_period(period),
            'unit_summary': unit_summary,
            'frame': public_frame(selected['frame']) if params.get('include_frame') == '1' and not unit_id else []}


def find_feature(app, base, catalog, params):
    if params.get('period_id'):
        periods = [pick_period(base, catalog, params['period_id'], params.get('zone_id'))]
    else:
        periods = [period for period in catalog['periods'] if not params.get('zone_id') or period['zone_id'] == params['zone_id']]
    identifier = params.get('id') or params.get('occurrence_id')
    version = params.get('version_id')
    feature = None
    for period in periods:
        for row in load_product(base, period)['features']:
            props = row['properties']
            if ((not identifier or identifier in (props['occurrence_id'], props['patch_id'])) and
                    (not version or version == props['version_id'])):
                feature = row
    if feature is None and version:
        archive = base / 'versions' / f'{version}.json'
        if len(version) == 24 and all(ch in '0123456789abcdef' for ch in version) and archive.is_file():
            archived = read_json(archive)
            props = archived['properties']
            if not identifier or identifier in (props['occurrence_id'], props['patch_id']):
                feature = archived
    if feature is None:
        raise ValueError('配对场景、斑块或数据版本不存在。')
    units = registered_units(app, feature['properties']['zone_id'])
    return overlap_units(units, catalog, [feature])[0]


def history(base, catalog, feature):
    props = feature['properties']
    present = {props['occurrence_id']: props}
    for row in catalog['periods']:
        if row['zone_id'] == props['zone_id']:
            for candidate in load_product(base, row)['features']:
                data = candidate['properties']
                present.setdefault(data['occurrence_id'], data)
    # Return the entire connected component, including branches from splits or joins.
    graph = defaultdict(set)
    for item in present.values():
        for parent in item['parents']:
            child, prior = item['occurrence_id'], parent['occurrence_id']
            if prior in present:
                graph[prior].add(child)
                graph[child].add(prior)
    seen = {props['occurrence_id']}
    pending = list(seen)
    while pending:
        current = pending.pop()
        neighbors = graph[current] - seen
        seen.update(neighbors)
        pending.extend(neighbors)
    keys = ('period_id', 'patch_id', 'occurrence_id', 'version_id', 'before_date', 'after_date', 'before_scene_id',
            'after_scene_id', 'category', 'area_ha', 'parents')
    return [{key: present[identity][key] for key in keys} for identity in sorted(seen, key=lambda key: (present[key]['after_date'], key))]


def legacy_events(record):
    """Extract site-evidence dates and archived findings from the old task format."""
    labels = {'confirmed': '原记录标记异常', 'cleared': '原记录未见异常', 'unknown': '原记录无法判定'}
    return [{'action': 'field_check' if event['action'] == 'survey' else 'revisit',
             'date': event.get('date'), 'legacy_finding': labels.get(event.get('outcome'), '原记录未填结论'),
             'reference_available': bool(event.get('evidence'))}
            for event in record.get('history', ()) if event.get('action') in ('survey', 'recheck')]


def public_review(record, *, legacy=False, detail=False):
    keys = ('id', 'version', 'zone_id', 'period_id', 'patch_id', 'occurrence_id', 'version_id', 'unit_id', 'route', 'created')
    public = {key: record.get(key) for key in keys}
    events = legacy_events(record) if legacy else record.get('events', [])
    counts = Counter(event['action'] for event in events)
    status = 'historical_evidence' if legacy else record['status']
    unit = record.get('unit_binding') or {}
    public.update(status=status, status_label=REVIEW_STATES[status], legacy_evidence=legacy,
                  observations_count=counts['observe'], field_checks_count=counts['field_check'],
                  revisits_count=counts['revisit'], updated=events[-1].get('date') if events else None)
    public['unit_binding'] = {key: unit.get(key) for key in ('geometry_version', 'area_ha', 'boundary_source_id')} if unit else None
    if detail:
        event_fields = ('action', 'date', 'observer', 'evidence', 'observation', 'conclusion', 'legacy_finding', 'reference_available')
        public['events'] = [{key: row[key] for key in event_fields if key in row} for row in events]
        public['unit_name'] = unit.get('name')
        public['evidence_snapshot'] = {key: record['snapshot'].get(key) for key in ('assessment_ha', 'geometry', 'category')}
    return public


def get_review(db, identifier):
    row = db.execute("SELECT kind,body FROM inspection22 WHERE id=? AND kind IN ('review','task')", (identifier,)).fetchone()
    if row is None:
        raise ValueError('评估记录不存在或不在当前工作区。')
    record = json.loads(row['body'])
    legacy = row['kind'] == 'task'
    if legacy:
        if not legacy_events(record):
            raise ValueError('历史条目没有可用于评估的现场证据。')
        candidate = record.get('candidate') or {}
        props = candidate.get('properties') or {}
        unit = record.get('unit_binding') or {}
        record['snapshot'] = {'assessment_ha': unit.get('area_ha', props.get('area_ha')),
                              'geometry': unit.get('geometry', candidate.get('geometry')), 'category': props.get('category')}
    return record, legacy


def review_create(app, base, catalog, body):
    only(body, 'zone_id', 'period_id', 'occurrence_id', 'version_id', 'unit_id')
    for key in ('occurrence_id', 'period_id', 'version_id'):
        required(body, key, 100)
    feature = find_feature(app, base, catalog, body)
    props = feature['properties']
    if props['period_id'] != body['period_id']:
        raise ValueError('请选择斑块原始对照时段。')
    unit_id = body.get('unit_id')
    overlap = next((item for item in props['unit_overlaps'] if item['unit_id'] == unit_id), None)
    if unit_id and not overlap:
        raise ValueError('所选竣工小班与该斑块没有可核算的相交面积。')
    route = ('observe' if overlap and props['route'] == 'field_check' and overlap['area_ha'] < CONCORDANCE['min_patch_ha']
             else props['route'])
    evidence_class = 'evaluator_observation' if mode(app) == 'work' else 'demonstration'
    record = {'id': uuid4().hex, 'version': 1, 'status': 'awaiting_evidence', 'zone_id': props['zone_id'],
              'period_id': props['period_id'], 'patch_id': props['patch_id'], 'occurrence_id': props['occurrence_id'],
              'version_id': props['version_id'], 'route': route, 'unit_id': overlap['unit_id'] if overlap else None,
              'unit_binding': overlap, 'candidate': feature, 'created': now(), 'evidence_class': evidence_class,
              'snapshot': {'assessment_ha': overlap['area_ha'] if overlap else props['area_ha'],
                           'geometry': overlap['geometry'] if overlap else feature['geometry'], 'category': props['category']},
              'events': []}
    identity = digest('review', props['version_id'], overlap['geometry_version'] if overlap else None)
    with app.db() as db:
        initialize(db)
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute("SELECT body FROM inspection22 WHERE kind='review' AND scope_id=? AND source_id=?",
                              (props['zone_id'], identity)).fetchone()
        if existing:
            return public_review(json.loads(existing['body']), detail=True)
        return public_review(insert(db, 'review', props['zone_id'], identity, record), detail=True)


def review_update(app, identifier, body):
    only(body, 'version', 'action', 'date', 'observer', 'observation', 'evidence', 'conclusion')
    action, conclusion = body.get('action'), body.get('conclusion')
    if action not in REVIEW_TYPES:
        raise ValueError('请选择补充观测、现场复核或复访。')
    if conclusion not in REVIEW_RESULTS:
        raise ValueError('请选择观察结论。')
    with app.db() as db:
        initialize(db)
        db.execute('BEGIN IMMEDIATE')
        review, legacy = get_review(db, identifier)
        if legacy:
            raise ValueError('历史现场证据已归档，当前记录为只读。')
        events = review['events']
        if action == 'revisit' and not any(event['action'] == 'field_check' for event in events):
            raise ValueError('登记首次现场复核后即可记录复访。')
        event = {'action': action, 'recorded_utc': now(), 'date': day(body, 'date'),
                 'observer': required(body, 'observer', 160), 'observation': required(body, 'observation'),
                 'evidence': required(body, 'evidence'), 'conclusion': conclusion}
        if events and event['date'] < events[-1]['date']:
            raise ValueError('观察日期不得早于已有评估记录。')
        events.append(event)
        observed_actions = {event['action'] for event in events}
        review['status'] = ('revisited' if 'revisit' in observed_actions else 'field_checked' if 'field_check' in observed_actions else 'observed')
        return public_review(change(db, review, body), detail=True)


def campaign_create(app, base, catalog, body):
    only(body, 'period_id', 'zone_id', 'counts', 'label')
    period = pick_period(base, catalog, body.get('period_id'), body.get('zone_id'))
    data = load_product(base, period)
    period, frame = data.get('period', period), data['frame']
    if not frame:
        raise ValueError('该时段缺少足够的有效观察，不能建立概率样本。')
    label = required(body, 'label', 160)
    if not isinstance(body.get('counts'), dict):
        raise ValueError('请给出每个抽样层的抽样数量。')
    groups = defaultdict(list)
    for unit in frame:
        groups[unit['properties']['stratum']].append(unit)
    only(body['counts'], *PUBLIC_STRATA.values())
    counts = {key: body['counts'].get(label, 0) for key, label in PUBLIC_STRATA.items()}
    for key in STRATA:
        size, selected = len(groups[key]), counts.get(key, 0)
        if type(selected) is not int or not min(2, size) <= selected <= size:
            raise ValueError('各非空层须有盲核样本，非普查层至少抽取两个格块。')
    seed = randbits(63)
    randomizer = random.Random(seed)
    campaign = {'id': uuid4().hex, 'version': 1, 'zone_id': period['zone_id'], 'period_id': period['period_id'],
                'period': public_period(period), 'frame_version': period['frame_version'], 'label': label, 'created': now(),
                'protocol': SAMPLE_PROTOCOL, 'seed': str(seed), 'population': {key: len(groups[key]) for key in STRATA},
                'counts': {key: counts.get(key, 0) for key in STRATA}, 'mode': mode(app)}
    with app.db() as db:
        initialize(db)
        db.execute('BEGIN IMMEDIATE')
        for prior in rows(db, 'campaign', period['zone_id']):
            if (prior['period_id'] == period['period_id'] and prior['frame_version'] == period['frame_version']
                    and prior.get('protocol') == SAMPLE_PROTOCOL):
                raise RuntimeError('该时段与抽样框已有一份盲核记录。请继续使用已登记样本。')
        insert(db, 'campaign', period['zone_id'], digest(SAMPLE_PROTOCOL, period['frame_version']), campaign)
        for key in STRATA:
            units = sorted(groups[key], key=lambda feature: feature['properties']['sample_unit_id'])
            for feature in randomizer.sample(units, campaign['counts'][key]):
                props = feature['properties']
                probability = campaign['counts'][key] / len(units)
                sample = {'id': uuid4().hex, 'version': 1, 'campaign_id': campaign['id'], 'zone_id': period['zone_id'],
                          'period_id': period['period_id'], 'feature': feature, 'inclusion_probability': probability,
                          'weight': 1 / probability, 'sample_unit_id': props['sample_unit_id'], 'stratum': key,
                          'area_ha': props['area_ha'], 'mode': campaign['mode'], 'visits': []}
                insert(db, 'sample', campaign['id'], props['sample_unit_id'], sample)
    return public_campaign(campaign)


def sample_update(app, identifier, body):
    only(body, 'version', 'outcome', 'date', 'observer', 'evidence', 'person_hours', 'missing_reason',
         'independent', 'whole_unit_verified', 'reference_before_date', 'reference_after_date', 'change_area_ha')
    with app.db() as db:
        initialize(db)
        db.execute('BEGIN IMMEDIATE')
        sample = get_row(db, 'sample', identifier)
        campaign = get_row(db, 'campaign', sample['campaign_id'])
        if campaign.get('protocol') != SAMPLE_PROTOCOL:
            raise ValueError('旧版盲核记录已归档，当前记录为只读。')
        outcome = body.get('outcome')
        if outcome not in ('positive', 'negative', 'unknown'):
            raise ValueError('请选择检出减弱变化、未检出减弱变化或无法核定。')
        visit = {'outcome': outcome, 'date': day(body, 'date'), 'recorded_utc': now(),
                 'observer': required(body, 'observer', 160), 'evidence': required(body, 'evidence'),
                 'person_hours': finite(body.get('person_hours'))}
        if sample['visits'] and visit['date'] < sample['visits'][-1]['date']:
            raise ValueError('访问日期不得早于已登记的访问。')
        if outcome == 'unknown':
            visit['missing_reason'] = required(body, 'missing_reason')
        else:
            if body.get('independent') is not True or body.get('whole_unit_verified') is not True:
                raise ValueError('请确认按独立资料盲判，并核查或判读整个入样有效范围。')
            visit['reference_before_date'] = day(body, 'reference_before_date')
            visit['reference_after_date'] = day(body, 'reference_after_date')
            if visit['reference_before_date'] >= visit['reference_after_date']:
                raise ValueError('参考基期必须早于参考评估期。')
            period = campaign['period']
            for key in ('before_date', 'after_date'):
                change_days = abs((date.fromisoformat(visit['reference_' + key]) - date.fromisoformat(period[key])).days)
                if change_days > 15:
                    raise ValueError('独立判读资料应与卫星基期和评估期分别相差不超过 15 天。')
            visit['independent'] = True
            visit['whole_unit_verified'] = True
            visit['change_area_ha'] = 0. if outcome == 'negative' else (
                finite(body['change_area_ha'], 0.0000001, sample['area_ha']) if body.get('change_area_ha') not in (None, '') else None)
        sample['visits'].append(visit)
        return public_sample(change(db, sample, body), campaign)


def public_campaign(record):
    fields = ('id', 'version', 'zone_id', 'period_id', 'frame_version', 'created', 'protocol', 'mode')
    output = {key: record.get(key) for key in fields}
    legacy = record.get('protocol') != SAMPLE_PROTOCOL
    output.update(period=public_period(record['period']), label='历史盲核记录' if legacy else record['label'],
                  legacy_evidence=legacy, population=public_strata(record['population']), counts=public_strata(record['counts']))
    if not legacy:
        output['seed'] = record['seed']
    return output


def blind_frame(samples):
    return {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': row['feature']['geometry'],
         'properties': {'sample_unit_id': row['sample_unit_id'], 'area_ha': row['area_ha']}}
        for row in sorted(samples, key=lambda sample: sample['sample_unit_id'])]}


def public_sample(record, campaign):
    fields = ('id', 'version', 'campaign_id', 'zone_id', 'period_id', 'inclusion_probability', 'weight',
              'sample_unit_id', 'area_ha', 'mode')
    output = {key: record.get(key) for key in fields}
    output.update(stratum=PUBLIC_STRATA[record['stratum']], feature=public_frame([record['feature']])[0])
    if campaign.get('protocol') == SAMPLE_PROTOCOL:
        evidence = ('outcome', 'date', 'observer', 'evidence', 'person_hours', 'missing_reason', 'reference_before_date',
                    'reference_after_date', 'whole_unit_verified', 'independent', 'change_area_ha')
        output['visits'] = [{key: visit[key] for key in evidence if key in visit} for visit in record['visits']]
    else:
        output['visits'] = [{'date': visit.get('date'), 'legacy_evidence': True} for visit in record['visits']]
    return output


def design_estimate(groups, numerator, denominator=None):
    """Stratified SRSWOR totals and first-order ratio variance with finite-population correction."""
    total = sum(weight * sum(numerator(row) for row in records) for _, weight, records in groups)
    scale = 1. if denominator is None else sum(weight * sum(denominator(row) for row in records) for _, weight, records in groups)
    if scale <= 0:
        return {'estimate': None, 'ci95': None, 'interval_status': 'zero_estimated_denominator'}
    estimate = total / scale
    variance = 0.
    for size, weight, records in groups:
        n = len(records)
        if n == size:
            continue
        residuals = [numerator(row) - (estimate * denominator(row) if denominator else 0) for row in records]
        mean = sum(residuals) / n
        sample_variance = sum((value - mean) ** 2 for value in residuals) / (n - 1)
        variance += size ** 2 * (1 - n / size) * sample_variance / n
    if variance == 0 and any(size > len(records) for size, _, records in groups):
        return {'estimate': estimate, 'ci95': None, 'interval_status': 'sample_has_no_estimable_variation'}
    error = 1.96 * math.sqrt(variance) / scale
    upper = min(1, estimate + error) if denominator else estimate + error
    return {'estimate': estimate, 'ci95': [max(0, estimate - error), upper], 'interval_status': 'design_based_approximation'}


def campaign_statistics(campaign, samples):
    if campaign.get('protocol') != SAMPLE_PROTOCOL:
        return {'campaign_id': campaign['id'], 'zone_id': campaign['zone_id'], 'period_id': campaign['period_id'],
                'status': 'historical_protocol', 'estimates': None, 'person_hours': None}
    valid = defaultdict(list)
    person_hours = sum(visit['person_hours'] for row in samples for visit in row['visits'])
    for row in samples:
        if row['visits'] and row['visits'][-1]['outcome'] in ('positive', 'negative'):
            visit = row['visits'][-1]
            truth = visit['outcome'] == 'positive'
            valid[row['stratum']].append({'positive': truth, 'alert': row['stratum'] == 'alert', 'area': visit.get('change_area_ha')})
    complete = {key: len(valid[key]) for key in STRATA}
    positives = sum(row['positive'] for strata in valid.values() for row in strata)
    result = {'campaign_id': campaign['id'], 'zone_id': campaign['zone_id'], 'period_id': campaign['period_id'],
              'protocol': SAMPLE_PROTOCOL, 'status': 'demonstration' if campaign['mode'] == 'demo' else 'awaiting_complete_sample',
              'selected': public_strata(campaign['counts']), 'population': public_strata(campaign['population']),
              'completed': public_strata(complete), 'change_sample_units': positives, 'person_hours': person_hours,
              'estimates': None}
    if complete != campaign['counts'] or campaign['mode'] == 'demo':
        return result
    groups = [(campaign['population'][key], campaign['population'][key] / complete[key], valid[key])
              for key in STRATA if complete[key]]
    tp = lambda row: row['positive'] and row['alert']
    fn = lambda row: row['positive'] and not row['alert']
    result['status'] = 'estimated'
    result['estimates'] = {
        'precision': design_estimate(groups, tp, lambda row: row['alert']),
        'recall': design_estimate(groups, tp, lambda row: row['positive']),
        'false_negative_rate': design_estimate(groups, fn, lambda row: row['positive']),
        'true_positive_units': design_estimate(groups, tp), 'missed_positive_units': design_estimate(groups, fn),
        'false_positive_units': design_estimate(groups, lambda row: not row['positive'] and row['alert']),
        'true_negative_units': design_estimate(groups, lambda row: not row['positive'] and not row['alert']),
        'missed_change_ha': design_estimate(groups, lambda row: row['area'] if not row['alert'] else 0)
                             if all(row['area'] is not None for row in valid['no_alert']) else None,
    }
    return result


def handle_get(app, action='summary', params=None):
    base, catalog = assets(app)
    params = params or {}
    if action == 'patches':
        return feature_set(app, base, catalog, params)
    if action == 'pairs':
        grouped = comparison_rows(base, catalog)
        pairs = [row for row in grouped if (not params.get('zone_id') or row['zone_id'] == params['zone_id']) and
                 (not params.get('season') or row['season'] == params['season']) and
                 (not params.get('before_date') or row['before_date'] == params['before_date']) and
                 (not params.get('after_date') or row['after_date'] == params['after_date'])]
        return {'count': len(pairs), 'pairs': pairs}
    if action == 'patch':
        if not params.get('id') and not params.get('version_id'):
            raise ValueError('须提供斑块或版本编号。')
        feature = find_feature(app, base, catalog, params)
        return {'feature': feature, 'history': history(base, catalog, feature)}
    zone_id = params.get('zone_id')
    with app.db() as db:
        initialize(db)
        if action.startswith('reviews/'):
            record, legacy = get_review(db, action.split('/', 1)[1])
            return public_review(record, legacy=legacy, detail=True)
        if action.startswith('campaigns/'):
            _, identifier, *format = action.split('/')
            campaign = get_row(db, 'campaign', identifier)
            samples = rows(db, 'sample', campaign['id'])
            if format == ['blind']:
                return blind_frame(samples)
            if format:
                raise ValueError('评估接口不存在。')
            return {'campaign': public_campaign(campaign), 'samples': [public_sample(sample, campaign) for sample in samples],
                    'statistics': campaign_statistics(campaign, samples)}
        if action not in ('', 'summary'):
            raise ValueError('评估接口不存在。')
        campaigns = rows(db, 'campaign', zone_id)
        stats = [campaign_statistics(campaign, rows(db, 'sample', campaign['id'])) for campaign in campaigns]
        reviews = [public_review(record) for record in rows(db, 'review', zone_id)]
        reviews.extend(public_review(record, legacy=True) for record in rows(db, 'task', zone_id) if legacy_events(record))
    return {'status': 'available' if catalog['data_version'] else 'missing_products', 'mode': mode(app),
            'data_version': catalog['data_version'], 'method': catalog['method'], 'rules': catalog.get('rules'),
            'scope': catalog.get('scope'), 'zones': [zone for zone in catalog['zones'] if not zone_id or zone['id'] == zone_id],
            'periods': [public_period(row) for row in catalog['periods'] if not zone_id or row['zone_id'] == zone_id],
            'available_pair_count': sum(not zone_id or row['zone_id'] == zone_id for row in comparison_rows(base, catalog)),
            'reviews': reviews, 'campaigns': [public_campaign(campaign) for campaign in campaigns], 'statistics': stats,
            'progress': {'total': len(reviews), 'states': dict(Counter(row['status'] for row in reviews)),
                         'records_with_revisits': sum(row['revisits_count'] > 0 for row in reviews)},
            'validation_scope': '抽样总体为分区时段内共同有效范围的 100 m 格块，按块内是否有减弱候选分层。缺测面积单列。',
            'validation_status': ('estimated' if any(row['status'] == 'estimated' for row in stats)
                                  else 'demonstration' if mode(app) == 'demo' else 'awaiting_independent_field_records')}


def handle_post(app, action, body):
    base, catalog = assets(app)
    if action == 'reviews':
        return review_create(app, base, catalog, body)
    if action.startswith('reviews/'):
        return review_update(app, action.split('/', 1)[1], body)
    if action == 'campaigns':
        return campaign_create(app, base, catalog, body)
    if action.startswith('samples/'):
        return sample_update(app, action.split('/', 1)[1], body)
    raise ValueError('评估接口不存在。')
