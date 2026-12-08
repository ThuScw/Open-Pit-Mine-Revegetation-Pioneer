"""Engineering evidence, signed quantities and vegetation surveys, scoped to App.state."""
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re

from engineering_attachments import decode_upload, list_attachments, save_attachment, verified_document
from engineering_geometry import overlay


TABLES = ('sources', 'phases', 'units', 'measurements', 'scopes', 'policy_metrics', 'targets', 'batches', 'policies', 'plots', 'surveys')


def handle_field_get(app, action, params):
    from field_observation import handle_get
    return handle_get(app, action, params)


def handle_field_post(app, action, body):
    from field_observation import handle_post
    return handle_post(app, action, body)
LAYERS = ('tree', 'shrub', 'herb')
UNITS = ('ha', 'm', 'm3', 'plants', 'kg', 'items')
MEASURES = ('planting', 'replanting', 'seeding', 'tending', 'conservation', 'grading', 'topsoil', 'drainage', 'road', 'other')
KINDS = ('policy', 'standard', 'design_reference', 'approval', 'change', 'as_built', 'signature',
         'field', 'work_log', 'contract', 'official_summary', 'historical_review')
SEED = Path('data/engineering23/public.json')


def get_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def mode(app):
    return 'demo' if Path(app.state).name in {'state_demo', 'state_presentation'} else 'work'


def base_data(app):
    data = get_json(app.root / SEED)
    for table in TABLES:
        data.setdefault(table, [])
    design = get_json(app.root / 'data/xilutian21/design_zones.geojson')
    data['zones'] = []
    for item in design['features']:
        prop = item['properties']
        data['zones'].append({
            'zone_id': prop['id'], 'phase_id': 'phase-2024', 'name': prop['name'],
            'parent_id': prop['parent_id'], 'design_area_ha': prop['area_ha'],
            'reference_area_ha': prop['geometry_area_ha'], 'analysis_area_ha': prop['core_area_ha'],
            'status': 'design_reference', 'source_id': 'eia-2024',
            'geometry': item['geometry'], 'acceptance_eligible': False,
            'spatial_uncertainty_m': prop['spatial_uncertainty_m'], 'source_page': prop['source_page'],
            'spatial_limitations': prop['spatial_limitations'], **prop['design'],
        })
    if mode(app) == 'demo':
        for table, rows in get_json(app.root / 'data/engineering23/demo.json').items():
            data[table].extend(rows)
    return data


def get_data(db, seed):
    db.execute('''CREATE TABLE IF NOT EXISTS engineering23_records(
        category TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
        body TEXT NOT NULL, PRIMARY KEY(category,id))''')
    data = {key: rows.copy() for key, rows in seed.items()}
    for category, _id, version, body in db.execute(
        'SELECT category,id,version,body FROM engineering23_records ORDER BY category,id'
    ):
        data[category].append({**json.loads(body), 'version': version})
    return data


def label(value, field, optional=False):
    if optional and value in (None, ''):
        return None
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 1200:
        raise ValueError(f'{field}须为不超过1200字符的非空文本')
    return value.strip()


def identifier(value, field='编号'):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value):
        raise ValueError(f'{field}须为1—80位英文、数字、点、下划线或连字符')
    return value


def option(value, names, field):
    if value not in names:
        raise ValueError(f'{field}可选值为 {"、".join(names)}')
    return value


def iso(value, field, optional=False):
    if optional and value in (None, ''):
        return None
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError(f'{field}使用 YYYY-MM-DD')
    return date.fromisoformat(value).isoformat()


def number(value, field, low=0, high=1e10, *, integer=False, optional=False):
    if optional and value in (None, ''):
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{field}须为 {low} 至 {high} 的数字')
    if integer and int(value) != value:
        raise ValueError(f'{field}须为整数')
    return int(value) if integer else value


def choice(rows, value, field, optional=False, key='id'):
    if optional and value in (None, ''):
        return None
    match = next((row for row in rows if row[key] == value), None)
    if match is None:
        raise ValueError(f'{field}未找到：{value}')
    return match


def source(data, value, allowed=KINDS):
    row = choice(data['sources'], value, '证据编号')
    if row['kind'] not in allowed:
        raise ValueError(f'证据 {value} 的类型须为 {"、".join(allowed)}')
    return row


def region(data, value, optional=False):
    zone = choice(data['zones'], value, '参考分区', optional=optional, key='zone_id')
    return zone['zone_id'] if zone else None


def unique(data, table, key, record):
    if any(row['id'] != record['id'] and all(row.get(k) == record.get(k) for k in key)
           for row in data[table]):
        raise ValueError(f'{table} 已有相同口径的记录，请使用原编号和版本更新')


def validate(category, row, data):
    result = {'id': identifier(row.get('id'))}
    if category == 'sources':
        url = label(row.get('url'), '来源网址', True)
        if url and (not re.fullmatch(r'https?://[^\s]+', url) or '\\' in url):
            raise ValueError('链接须为 http 或 https 网址')
        return {**result, 'title': label(row.get('title'), '证据标题'),
                'issuer': label(row.get('issuer'), '发布/签署单位'),
                'kind': option(row.get('kind'), KINDS, '证据类型'),
                'date': iso(row.get('date'), '证据日期'), 'url': url,
                'locator': label(row.get('locator'), '文号、条款、页码或档案定位'),
                'document_version': label(row.get('document_version'), '文件版本'),
                'scope': label(row.get('scope'), '空间、时间或计量适用边界'),
                'notes': label(row.get('notes'), '说明', True)}
    if category == 'phases':
        approval = source(data, row.get('source_id'), ('approval', 'historical_review', 'design_reference'))
        status = {'approval': 'documented', 'historical_review': 'historical',
                  'design_reference': 'design_reference'}[approval['kind']]
        start, end = (iso(row.get(k), k, True) for k in ('start_date', 'end_date'))
        if start and end and end < start:
            raise ValueError('期次结束日期早于开始日期')
        return {**result, 'name': label(row.get('name'), '工程期次'), 'status': status,
                'source_id': approval['id'], 'start_date': start, 'end_date': end,
                'owner': label(row.get('owner'), '责任单位', True),
                'maintenance_due': iso(row.get('maintenance_due'), '管护到期日', True)}
    if category == 'policies':
        evidence = source(data, row.get('source_id'), ('policy', 'standard', 'approval', 'design_reference', 'contract', 'signature', 'work_log'))
        phase = choice(data['phases'], row.get('phase_id'), '期次', True)
        batch = choice(data['batches'], row.get('batch_id'), '措施批次', True)
        unit = choice(data['units'], row.get('unit_id') or (batch['unit_id'] if batch else None), '小班', True)
        measure = row.get('measure') or (batch['measure'] if batch else None)
        if measure is not None:
            option(measure, MEASURES, '适用措施')
        zone = region(data, row.get('zone_id'), True)
        if unit and ((phase and unit['phase_id'] != phase['id']) or (zone and unit['zone_id'] != zone)):
            raise ValueError('条款须关联同一期次与参考分区的小班')
        if batch and (batch['unit_id'] != unit['id'] or batch['measure'] != measure):
            raise ValueError('条款须关联同一小班及措施的实际作业批次')
        return {**result, 'source_id': evidence['id'], 'phase_id': unit['phase_id'] if unit else phase['id'] if phase else None,
                'zone_id': unit['zone_id'] if unit else zone, 'unit_id': unit['id'] if unit else None,
                'measure': measure, 'batch_id': batch['id'] if batch else None, 'clause': label(row.get('clause'), '依据条款'),
                'rule': label(row.get('rule'), '适用要求'), 'metric': label(row.get('metric'), '应用指标', True),
                'denominator': label(row.get('denominator'), '分母定义', True),
                'baseline': label(row.get('baseline'), '基期/参照定义', True),
                'due_date': iso(row.get('due_date'), '到期日', True), 'status': evidence['kind']}
    if category == 'units':
        phase = choice(data['phases'], row.get('phase_id'), '期次')
        stage = option(row.get('geometry_stage'), ('approved', 'as_built', 'none'), '小班边界阶段')
        accepted = {'approved': ('approval', 'change'), 'as_built': ('as_built', 'signature'),
                    'none': ('approval', 'change', 'as_built', 'work_log')}[stage]
        evidence = source(data, row.get('source_id'), accepted)
        geometry = row.get('geometry')
        if (stage == 'none') != (geometry is None):
            raise ValueError('已批准或竣工小班须有边界，未取得边界请选择 none')
        if geometry is not None:
            with overlay() as space:
                space.parse(geometry)
        return {**result, 'name': label(row.get('name'), '小班名称'), 'phase_id': phase['id'],
                'zone_id': region(data, row.get('zone_id'), True), 'geometry_stage': stage,
                'geometry': geometry, 'source_id': evidence['id'], 'notes': label(row.get('notes'), '小班说明', True)}
    if category in {'measurements', 'targets', 'batches'}:
        unit = choice(data['units'], row.get('unit_id'), '小班')
        result.update(unit_id=unit['id'], phase_id=unit['phase_id'], zone_id=unit['zone_id'])
    if category == 'measurements':
        return validate_measurement(row, result, data)
    if category == 'scopes':
        return validate_scope(row, result, data)
    if category == 'policy_metrics':
        return validate_policy_metric(row, result, data)
    if category == 'targets':
        evidence = source(data, row.get('source_id'), ('approval', 'design_reference', 'policy', 'work_log', 'field'))
        layer = option(row.get('layer'), LAYERS, '目标层级')
        metric = option(row.get('metric'), ('cover_pct', 'target_cover_pct', 'survival_pct',
                        'alive_density_per_ha', 'regeneration_density_per_ha', 'canopy_continuity_pct', 'bare_pct'), '目标指标')
        if layer == 'herb' and metric == 'survival_pct':
            raise ValueError('草本目标使用盖度或密度观测')
        if layer != 'tree' and metric == 'canopy_continuity_pct':
            raise ValueError('林冠连续性指标须选择乔木层')
        high = 100 if metric.endswith('_pct') else 1e10
        minimum = number(row.get('min_value'), '目标下限', high=high, optional=True)
        maximum = number(row.get('max_value'), '目标上限', high=high, optional=True)
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError('目标上下限次序无效')
        species = label(row.get('species'), '目标物种或群落')
        scope = option(row.get('scope', 'layer'), ('layer', 'species'), '目标口径')
        if scope == 'species' and metric == 'cover_pct':
            raise ValueError('种级盖度须使用 target_cover_pct')
        return {**result, 'source_id': evidence['id'], 'layer': layer, 'metric': metric,
                'species': species, 'scope': scope, 'min_value': minimum, 'max_value': maximum,
                'measure': option(row.get('measure'), MEASURES, '目标措施'),
                'effective_date': iso(row.get('effective_date'), '生效日', True),
                'check_due': iso(row.get('check_due'), '核查日期', True),
                'denominator': label(row.get('denominator'), '样方尺度和分母'),
                'status': 'approved' if evidence['kind'] == 'approval' else 'reference'}
    if category == 'batches':
        evidence = source(data, row.get('source_id'), ('as_built', 'signature', 'work_log'))
        measure = option(row.get('measure'), MEASURES, '批次作业措施')
        quantity_unit = option(row.get('unit'), UNITS, '实际量单位')
        quantity = number(row.get('actual_quantity'), '批次实做数量', integer=quantity_unit in ('plants', 'items'))
        return {**result, 'measure': measure, 'source_id': evidence['id'],
                'layer': option(row.get('layer'), LAYERS, '批次层级'),
                'date': iso(row.get('date'), '实施日期'), 'species': label(row.get('species'), '实际物种或对象'),
                'actual_quantity': quantity, 'unit': quantity_unit, 'notes': label(row.get('notes'), '批次说明', True)}
    if category == 'plots':
        return validate_plot(row, result, data)
    return validate_survey(row, result, data)


def validate_measurement(row, result, data):
    measure = option(row.get('measure'), MEASURES, '措施')
    unit = option(row.get('unit'), UNITS, '计量单位')
    result.update(measure=measure, unit=unit, denominator=label(row.get('denominator'), '同口径计量/分母定义'))
    unique(data, 'measurements', ('unit_id', 'measure', 'unit'), result)
    value_keys = ('planned_quantity', 'actual_quantity', 'signed_quantity')
    allowed = (('approval',), ('as_built',), ('signature',))
    sources = {}
    for key, types in zip(value_keys, allowed):
        stage = key.split('_')[0]
        value = number(row.get(key), key, integer=unit in ('plants', 'items'), optional=True)
        geometry = row.get(f'{stage}_geometry')
        source_id = row.get(f'{stage}_source_id')
        if value is not None or geometry is not None or source_id:
            sources[stage] = source(data, source_id, types)['id']
        if geometry is not None and unit != 'ha':
            raise ValueError('仅面状公顷计量可录入本条的计量边界')
        result.update({key: value, f'{stage}_geometry': geometry, f'{stage}_source_id': source_id})
    changes = row.get('changes', [])
    exclusions = row.get('exclusions', [])
    if not isinstance(changes, list) or not isinstance(exclusions, list):
        raise ValueError('变更单和排除区使用数组')
    if len(changes) > 50 or len(exclusions) > 100:
        raise ValueError('单条措施最多50条变更和100处排除区')
    if changes and result['planned_quantity'] is None and result['planned_geometry'] is None:
        raise ValueError('申请核算变更前须录入批准口径')
    versions = set()
    clean_changes, clean_exclusions = [], []
    with overlay() as space:
        planned_geometry = None
        for stage in ('planned', 'actual', 'signed'):
            if result[f'{stage}_geometry'] is not None:
                parsed = space.parse(result[f'{stage}_geometry'])
                if stage == 'planned':
                    planned_geometry = parsed
        previous = None
        for item in changes:
            if not isinstance(item, dict):
                raise ValueError('每条变更须为对象')
            ref = source(data, item.get('source_id'), ('change',))
            if ref['id'] in versions or (previous and ref['date'] < previous):
                raise ValueError('变更文件须唯一，并按批准时间和版本顺序录入')
            if result['planned_source_id'] and ref['date'] < source(data, result['planned_source_id'])['date']:
                raise ValueError('变更日期早于批准文件')
            previous = ref['date']
            versions.add(ref['id'])
            geometry = item.get('effective_geometry')
            delta = number(item.get('delta'), '变更增减量', -1e10, integer=unit in ('plants', 'items'), optional=True)
            if geometry is None and delta is None:
                raise ValueError('每条变更须有增减量或变更后完整范围')
            if geometry is not None:
                if unit != 'ha' or planned_geometry is None:
                    raise ValueError('有批准边界的公顷计量才能叠置变更边界')
                space.parse(geometry)
            clean_changes.append({'source_id': ref['id'], 'delta': delta, 'effective_geometry': geometry,
                                  'reason': label(item.get('reason'), '变更原因')})
        for item in exclusions:
            if not isinstance(item, dict):
                raise ValueError('每处排除区须为对象')
            if unit != 'ha' or planned_geometry is None:
                raise ValueError('有批准边界的公顷计量才能登记空间排除区')
            ref = source(data, item.get('source_id'), ('approval', 'change'))
            geometry = item.get('geometry')
            space.parse(geometry)
            clean_exclusions.append({'source_id': ref['id'], 'geometry': geometry,
                                     'reason': label(item.get('reason'), '排除理由')})
    quantity = result['planned_quantity']
    if quantity is not None:
        for change in clean_changes:
            if change['delta'] is None:
                quantity = None
                break
            quantity += change['delta']
            if quantity < 0:
                raise ValueError('变更后工程量不能为负')
    if not sources and not clean_changes:
        raise ValueError('至少须登记一项数量或空间计量证据')
    return {**result, 'changes': clean_changes, 'exclusions': clean_exclusions,
            'notes': label(row.get('notes'), '对账备注', True)}


def validate_plot(row, result, data):
    role = option(row.get('role'), ('restoration', 'reference'), '样方角色')
    unit = choice(data['units'], row.get('unit_id'), '小班', role == 'reference')
    ref = source(data, row.get('source_id'), ('field',))
    geom = row.get('geometry')
    with overlay() as space:
        plot_geom = space.parse(geom, area=False)
        if unit and unit['geometry'] and role == 'restoration' and not space.covers(space.parse(unit['geometry']), plot_geom):
            raise ValueError('工程样方须位于登记小班范围内')
    return {**result, 'name': label(row.get('name'), '固定样方名称'), 'role': role,
            'unit_id': unit['id'] if unit else None, 'zone_id': unit['zone_id'] if unit else region(data, row.get('zone_id'), True),
            'phase_id': unit['phase_id'] if unit else None, 'source_id': ref['id'], 'geometry': geom,
            'plot_area_m2': number(row.get('plot_area_m2'), '现场样方面积 m²', 0.0001, 1e8),
            'match_group': label(row.get('match_group'), '匹配组编号', True),
            'stratum': label(row.get('stratum'), '坡位/底材/群落分层'),
            'location_error_m': number(row.get('location_error_m'), '定位误差 m', high=1000)}


def validate_scope(row, result, data):
    phase = choice(data['phases'], row.get('phase_id'), '期次')
    unit = choice(data['units'], row.get('unit_id'), '小班', True)
    if unit and unit['phase_id'] != phase['id']:
        raise ValueError('责任范围须关联同一期次的小班')
    allowed = {'responsibility': ('approval', 'change', 'signature'),
               'greening': ('approval', 'change', 'signature'), 'vegetated': ('field', 'as_built', 'signature')}
    vegetation_status = option(row.get('vegetation_status') or 'pending', ('pending', 'mapped', 'verified_zero'), '林草核实状态')
    exclusions = row.get('exclusions', [])
    if not isinstance(exclusions, list) or len(exclusions) > 100:
        raise ValueError('可绿化排除区须为不超过100条的数组')
    clean = []
    with overlay() as space:
        geometries = {}
        for name, kinds in allowed.items():
            geometry = row.get(f'{name}_geometry')
            source_id = row.get(f'{name}_source_id')
            if geometry is not None:
                source(data, source_id, kinds)
                geometries[name] = space.parse(geometry)
            elif name == 'vegetated' and vegetation_status == 'verified_zero':
                source(data, source_id, kinds)
            elif name == 'responsibility' or source_id:
                raise ValueError(f'{name} 缺有出处的正式边界')
            result.update({f'{name}_geometry': geometry, f'{name}_source_id': source_id})
        for name in ('greening', 'vegetated'):
            if name in geometries and not space.covers(geometries['responsibility'], geometries[name]):
                raise ValueError(f'{name} 边界超出同一责任范围，请先核对')
        if exclusions and 'greening' not in geometries:
            raise ValueError('扣除排除区须先取得可绿化候选范围')
        for item in exclusions:
            if not isinstance(item, dict):
                raise ValueError('每条排除区须为对象')
            geometry = item.get('geometry')
            if not space.covers(geometries['responsibility'], space.parse(geometry)):
                raise ValueError('排除区须位于责任范围内')
            ref = source(data, item.get('source_id'), ('approval', 'change', 'signature'))
            clean.append({'geometry': geometry, 'source_id': ref['id'], 'reason': label(item.get('reason'), '排除原因')})
        if ('vegetated' in geometries) != (vegetation_status == 'mapped'):
            raise ValueError('林草边界仅对应 mapped 状态；无边界请选择待取得或经核实为零')
    return {**result, 'phase_id': phase['id'], 'zone_id': unit['zone_id'] if unit else region(data, row.get('zone_id'), True),
            'unit_id': unit['id'] if unit else None, 'name': label(row.get('name'), '责任范围名称'),
            'as_of': iso(row.get('as_of'), '同口径统计日期'), 'exclusions': clean,
            'vegetation_status': vegetation_status,
            'denominator': label(row.get('denominator'), '林草计量范围、内外判定及计量规则')}


def validate_survey(row, result, data):
    plot = choice(data['plots'], row.get('plot_id'), '样方')
    src = source(data, row.get('source_id'), ('field',))
    layer = option(row.get('layer'), LAYERS, '调查层级')
    species = label(row.get('species'), '物种（或该层全部）')
    scope = option(row.get('scope', 'layer'), ('layer', 'species'), '调查口径')
    batch = choice(data['batches'], row.get('batch_id'), '实做批次', True)
    measure = row.get('measure')
    if measure is not None:
        option(measure, MEASURES, '调查措施')
    observed_date = iso(row.get('date'), '调查日期')
    if batch and (plot['role'] != 'restoration' or plot['unit_id'] != batch['unit_id'] or layer != batch['layer']
                  or observed_date < batch['date'] or (scope == 'species' and species != batch['species'])
                  or (measure and measure != batch['measure'])):
        raise ValueError('调查日期、样方、层级及物种须与登记的实做批次相符')
    result.update(plot_id=plot['id'], batch_id=batch['id'] if batch else None, scope=scope, measure=batch['measure'] if batch else measure,
                  species=species, layer=layer, date=observed_date, source_id=src['id'])
    unique(data, 'surveys', ('plot_id', 'batch_id', 'date', 'layer', 'scope', 'species'), result)
    sampled, alive, dead, unknown, regeneration = (
        number(row.get(k), k, high=1e7, integer=True, optional=True)
        for k in ('sampled_count', 'alive_count', 'dead_count', 'unknown_count', 'regeneration_count'))
    if any(v is not None for v in (sampled, alive, dead, unknown)):
        if None in (sampled, alive, dead, unknown) or sampled != alive + dead + unknown:
            raise ValueError('须同时录入抽查、存活、死亡、未知株数，后3项之和等于抽查株数')
        if batch and batch['measure'] in ('planting', 'replanting') and batch['unit'] == 'plants' and sampled > batch['actual_quantity']:
            raise ValueError('样方抽查株数不能超过该实栽批次记录的总株数')
    cover, target_cover, bare, canopy = (number(row.get(k), k, high=100, optional=True)
                                       for k in ('cover_pct', 'target_cover_pct', 'bare_pct', 'canopy_continuity_pct'))
    if cover is not None and target_cover is not None and target_cover > cover:
        raise ValueError('目标植被盖度不能超过同层总盖度')
    if canopy is not None and layer != 'tree':
        raise ValueError('林冠连续性现场指标须选择乔木层')
    community = option(row.get('community_type') or 'unclassified', ('unclassified', 'pure', 'mixed', 'not_detected'), '目标组成判读')
    if community == 'not_detected' and target_cover not in (0, None):
        raise ValueError('未检出目标植物时其盖度应为0或留空')
    bare_geometry = row.get('bare_geometry')
    if bare_geometry is not None:
        if not bare or plot['geometry']['type'] == 'Point':
            raise ValueError('裸斑边界须配有大于零的裸斑率和面状样方范围')
        with overlay() as space:
            if not space.covers(space.parse(plot['geometry']), space.parse(bare_geometry)):
                raise ValueError('裸斑须位于调查样方范围内')
    if not any(v is not None for v in (sampled, regeneration, cover, target_cover, bare, canopy)):
        raise ValueError('至少录入一项现场观测')
    surveyed_area = number(row.get('surveyed_area_m2'), '有效调查面积 m²', 0.0001, plot['plot_area_m2'])
    return {**result, 'method': label(row.get('method'), '调查方法'),
            'season': option(row.get('season'), ('spring', 'summer', 'autumn', 'winter'), '物候/同期窗口'),
            'observer': label(row.get('observer'), '调查人或单位'), 'surveyed_area_m2': surveyed_area,
            'sampled_count': sampled, 'alive_count': alive, 'dead_count': dead, 'unknown_count': unknown,
            'regeneration_count': regeneration, 'cover_pct': cover, 'target_cover_pct': target_cover,
            'bare_pct': bare, 'canopy_continuity_pct': canopy, 'community_type': community, 'bare_geometry': bare_geometry,
            'phenology': label(row.get('phenology'), '物候/养护状态', True),
            'notes': label(row.get('notes'), '调查备注', True)}


def validate_policy_metric(row, result, data):
    phase = choice(data['phases'], row.get('phase_id'), '期次')
    unit = choice(data['units'], row.get('unit_id'), '小班', True)
    if unit and unit['phase_id'] != phase['id']:
        raise ValueError('政策评估范围须关联同一期次的小班')
    scope_source = source(data, row.get('scope_source_id'), ('approval', 'change', 'field', 'as_built', 'signature'))
    baseline = source(data, row.get('baseline_source_id'), ('field', 'as_built', 'signature'))
    assessment = source(data, row.get('assessment_source_id'), ('field', 'as_built', 'signature'))
    start, end, assess_start, assess_end = (iso(row.get(key), key) for key in (
        'baseline_start_date', 'baseline_end_date', 'assessment_start_date', 'assessment_end_date'))
    if not start < end < assess_start < assess_end:
        raise ValueError('基期和评估期各须有生长季日期范围，基期先于评估期，两个时段互不重叠')
    coverage_unit = option(row.get('coverage_unit'), ('pct',), '盖度计量单位')
    geometry = row.get('scope_geometry')
    if geometry is not None:
        with overlay() as space:
            area = space.area(space.parse(geometry))
    else:
        area = None
    eligible = number(row.get('eligible_vegetated_ha'), '适用植被覆盖区域面积 ha', 0.000001, 1e8)
    return {**result, 'policy_id': 'hj1272-a4', 'phase_id': phase['id'], 'unit_id': unit['id'] if unit else None,
            'zone_id': unit['zone_id'] if unit else region(data, row.get('zone_id'), True),
            'scope_source_id': scope_source['id'], 'baseline_source_id': baseline['id'], 'assessment_source_id': assessment['id'],
            'scope_geometry': geometry, 'outline_ha': rounded(area), 'eligible_vegetated_ha': eligible,
            'scope': label(row.get('scope'), '固定的有植被覆盖评估范围及纳入依据'),
            'season_window': label(row.get('season_window'), '可比较的生长季完整观测窗口'),
            'method': label(row.get('method'), '共同盖度统计与质控方法'), 'coverage_unit': coverage_unit,
            'baseline_start_date': start, 'baseline_end_date': end,
            'assessment_start_date': assess_start, 'assessment_end_date': assess_end,
            'baseline_coverage_pct': number(row.get('baseline_coverage_pct'), '基期生长季平均盖度', high=100),
            'assessment_coverage_pct': number(row.get('assessment_coverage_pct'), '评估期生长季平均盖度', high=100)}


def rounded(value):
    return None if value is None else round(value, 6)


def ratio(numerator, denominator, scale=100):
    return rounded(scale * numerator / denominator) if numerator is not None and denominator else None


def difference(first, second):
    return rounded(first - second) if first is not None and second is not None else None


def spatial_inputs(row, space):
    def parse(value):
        return space.parse(value) if value is not None else None

    planned, actual, signed = (parse(row.get(f'{stage}_geometry')) for stage in ('planned', 'actual', 'signed'))
    effective = planned
    for change in row['changes']:
        if change['effective_geometry'] is not None:
            effective = parse(change['effective_geometry'])
        elif change['delta'] != 0:
            effective = None
    excluded = space.union(parse(entry['geometry']) for entry in row['exclusions'])
    return {'planned': planned, 'effective': effective, 'actual': actual, 'signed': signed, 'excluded': excluded}


def area_balance(space, planned, effective, actual, signed, excluded):
    valid_effective = space.subtract(effective, excluded)
    actual_net, signed_net = (space.subtract(geom, excluded) for geom in (actual, signed))
    area = lambda geom: rounded(space.area(geom)) if geom is not None else None
    within_actual = space.intersection(valid_effective, actual_net)
    matching = valid_effective is not None and actual_net is not None
    matching_signed = valid_effective is not None and signed_net is not None
    return {
        'crs': 'EPSG:32651', 'planned_outline_ha': area(planned), 'effective_outline_ha': area(effective),
        'excluded_ha': (area(space.intersection(effective, excluded)) if excluded is not None else 0)
        if effective is not None else None,
        'exclusions_outside_effective_ha': area(space.subtract(excluded, effective)) if effective is not None and excluded is not None else None,
        'denominator_ha': area(valid_effective), 'actual_outline_ha': area(actual), 'signed_outline_ha': area(signed),
        'actual_on_denominator_ha': area(within_actual),
        'signed_on_denominator_ha': area(space.intersection(valid_effective, signed_net)),
        'actual_outside_denominator_ha': area(space.subtract(actual_net, valid_effective)) if matching else None,
        'signed_outside_denominator_ha': area(space.subtract(signed_net, valid_effective)) if matching_signed else None,
        'actual_in_exclusions_ha': area(space.intersection(actual, excluded)) if actual is not None and excluded is not None else None,
        'planned_missing_from_actual_ha': area(space.subtract(valid_effective, actual_net)) if matching else None,
        'actual_without_signed_ha': area(space.subtract(actual_net, signed_net))
        if actual_net is not None and signed_net is not None else None,
        'signed_outside_actual_ha': area(space.subtract(signed_net, actual_net))
        if actual_net is not None and signed_net is not None else None,
        'spatial_actual_pct': ratio(space.area(within_actual), space.area(valid_effective)) if matching else None,
    }


def ledger_data(rows, space):
    ledger, reconciliations, phase_areas = [], [], []
    measures, phases = defaultdict(list), defaultdict(list)
    for row in rows:
        plan, actual, signed = (row[f'{stage}_quantity'] for stage in ('planned', 'actual', 'signed'))
        deltas = [change['delta'] for change in row['changes']]
        change_quantity = sum(deltas) if all(delta is not None for delta in deltas) else None
        effective = rounded(plan + change_quantity) if plan is not None and change_quantity is not None else None
        source_ids = sorted({row[f'{stage}_source_id'] for stage in ('planned', 'actual', 'signed')
                             if row[f'{stage}_source_id']} | {entry['source_id'] for entry in row['changes'] + row['exclusions']})
        spatial = None
        if row['unit'] == 'ha':
            inputs = spatial_inputs(row, space)
            spatial = area_balance(space, **inputs)
            spatial.update(actual_sheet_minus_outline_ha=difference(actual, spatial['actual_outline_ha']),
                           signed_sheet_minus_outline_ha=difference(signed, spatial['signed_outline_ha']),
                           effective_sheet_minus_denominator_ha=difference(effective, spatial['denominator_ha']))
            # Exclusions apply to their own small unit and measure, preserving legitimate same-location work.
            eligible = {stage: space.subtract(geom, inputs['excluded']) for stage, geom in inputs.items()
                        if stage in ('effective', 'actual', 'signed')}
            measures[(row['phase_id'], row['measure'], row['denominator'])].append((row, eligible))
            phases[row['phase_id']].append((row, eligible))
        ability = signed is not None
        ledger.append({**row, 'change_quantity': rounded(change_quantity), 'effective_quantity': effective,
                       'signed_gap': difference(effective, signed), 'actual_minus_signed': difference(actual, signed),
                       'actual_pct': ratio(actual, effective), 'completion_pct': ratio(signed, effective),
                       'signature_status': 'signed' if ability else 'pending',
                       'source_ids': source_ids, 'spatial': spatial})

    def area_rollup(items):
        geometries = {stage: [eligible[stage] for row, eligible in items if eligible[stage] is not None]
                      for stage in ('effective', 'actual', 'signed')}
        merged = {stage: space.union(values) for stage, values in geometries.items()}
        return {'area_method': 'EPSG:32651; 各措施记录先按各自排除区扣除，再取几何并集',
                'record_count': len(items),
                'spatial_counts': {stage: len(values) for stage, values in geometries.items()},
                'spatial_missing_counts': {stage: len(items) - len(values) for stage, values in geometries.items()},
                'union_ha': {stage: rounded(space.area(merged[stage])) if values else None
                             for stage, values in geometries.items()},
                'sum_before_merge_ha': {stage: rounded(sum(space.area(geom) for geom in values)) if values else None
                                        for stage, values in geometries.items()},
                'overlap_ha': {stage: rounded(max(0, sum(space.area(geom) for geom in values) - space.area(merged[stage])))
                               if values else None for stage, values in geometries.items()},
                'balance': area_balance(space, None, merged['effective'], merged['actual'], merged['signed'], None),
                'unit_ids': sorted({row['unit_id'] for row, _ in items}),
                'zone_ids': sorted({row['zone_id'] for row, _ in items if row['zone_id']})}

    for (phase_id, measure, denominator), items in sorted(measures.items()):
        reconciliation = {'phase_id': phase_id, 'measure': measure, 'denominator': denominator, **area_rollup(items)}
        if any(reconciliation['spatial_missing_counts'][stage] for stage in ('actual', 'effective')):
            reconciliation['balance']['spatial_actual_pct'] = None
        reconciliations.append(reconciliation)
    for phase_id, items in sorted(phases.items()):
        phase_area = {'phase_id': phase_id, **area_rollup(items)}
        # The combined footprint spans measures with different denominators.
        phase_area['balance']['spatial_actual_pct'] = None
        phase_areas.append(phase_area)
    return ledger, reconciliations, phase_areas


def quantity_rollup(ledger):
    groups = defaultdict(list)
    for row in ledger:
        if row['unit'] != 'ha':
            groups[(row['phase_id'], row['measure'], row['unit'], row['denominator'])].append(row)
    results = []
    for (phase_id, measure, unit, denominator), rows in sorted(groups.items()):
        values = {name: [row[f'{name}_quantity'] for row in rows if row[f'{name}_quantity'] is not None]
                  for name in ('planned', 'effective', 'actual', 'signed')}
        received = {key: rounded(sum(items)) if items else None for key, items in values.items()}
        missing = {key: len(rows) - len(items) for key, items in values.items()}
        totals = {key: received[key] if not missing[key] else None for key in values}
        results.append({'phase_id': phase_id, 'measure': measure, 'unit': unit, 'denominator': denominator,
                        'record_count': len(rows), 'registered_quantity': received, 'missing_count': missing,
                        'quantity': totals, 'completion_pct': ratio(totals['signed'], totals['effective']),
                        'source_ids': sorted({source_id for row in rows for source_id in row['source_ids']})})
    return results


def restoration_rates(rows, space):
    output = []
    for row in rows:
        responsibility, greening, vegetated = (space.parse(row[f'{name}_geometry']) if row[f'{name}_geometry'] else None
                                                for name in ('responsibility', 'greening', 'vegetated'))
        excluded = space.union(space.parse(item['geometry']) for item in row['exclusions'])
        eligible = space.subtract(greening, excluded)
        forest_grass = (space.area(vegetated) if vegetated is not None
                        else 0 if row.get('vegetation_status') == 'verified_zero' else None)
        eligible_area = space.area(eligible) if eligible is not None else None
        outside = (space.area(space.subtract(vegetated, eligible))
                   if eligible_area is not None and forest_grass is not None else None)
        output.append({**row, 'responsibility_ha': rounded(space.area(responsibility)),
                       'eligible_greening_ha': rounded(eligible_area), 'forest_grass_ha': rounded(forest_grass),
                       'excluded_from_greening_ha': rounded(space.area(space.intersection(greening, excluded)))
                       if eligible_area is not None else None,
                       'forest_grass_outside_eligible_ha': rounded(outside),
                       'forest_grass_recovery_pct': ratio(forest_grass, eligible_area) if outside is not None and outside < 1e-6 else None,
                       'forest_grass_coverage_pct': ratio(forest_grass, space.area(responsibility)),
                       'recovery_status': 'reconcile_numerator' if outside is not None and outside >= 1e-6 else (
                           'calculated' if forest_grass is not None and eligible_area else 'missing_or_zero_denominator')})
    return output


def policy_evaluations(rows):
    output = []
    for row in rows:
        baseline, assessment = (Decimal(str(row[key])) for key in ('baseline_coverage_pct', 'assessment_coverage_pct'))
        relative = (assessment - baseline) / baseline * 100 if baseline else None
        score = None
        if relative is not None:
            if relative >= 5:
                score = 10
            elif relative > 0:
                score = float(6 + 4 * relative / 5)
            elif relative >= Decimal('-0.05'):
                score = 6
            else:
                score = 0
        output.append({**row, 'source_id': 'hj1272', 'relative_change_pct': rounded(float(relative)) if relative is not None else None,
                       'score': rounded(score), 'maximum_score': 10,
                       'outline_minus_eligible_ha': difference(row.get('outline_ha'), row['eligible_vegetated_ha']),
                       'assessment_status': 'calculated' if score is not None else 'zero_baseline'})
    return output


def vegetation_metrics(data):
    plots = {row['id']: row for row in data['plots']}
    batches = {row['id']: row for row in data['batches']}
    output = []
    for row in data['surveys']:
        plot = plots[row['plot_id']]
        batch = batches.get(row['batch_id'])
        sample, alive, dead, unknown = (row[key] for key in ('sampled_count', 'alive_count', 'dead_count', 'unknown_count'))
        known = alive + dead if alive is not None else None
        origin = 'field_sample' if plot['role'] == 'restoration' else 'field_reference'
        # Only a documented planting cohort supplies a planting-survival denominator.
        cohort = batch and batch['measure'] in ('planting', 'replanting') and batch['unit'] == 'plants'
        survival = cohort and sample is not None
        area = row['surveyed_area_m2']
        output.append({**row, **{key: plot[key] for key in ('unit_id', 'zone_id', 'phase_id', 'plot_area_m2', 'role', 'match_group', 'stratum')},
                       'status': origin, 'known_count': known,
                       'survival_known_pct': ratio(alive, known) if survival else None,
                       'survival_lower_pct': ratio(alive, sample) if survival else None,
                       'survival_upper_pct': ratio(alive + unknown, sample) if survival else None,
                       'batch_actual_quantity': batch['actual_quantity'] if batch else None,
                       'batch_unit': batch['unit'] if batch else None,
                       'batch_age_days': (date.fromisoformat(row['date']) - date.fromisoformat(batch['date'])).days if batch else None,
                       'alive_density_per_ha': ratio(alive, area, 10000),
                       'regeneration_density_per_ha': ratio(row['regeneration_count'], area, 10000)})
    return output


def survey_comparisons(rows):
    groups = defaultdict(list)
    grass = defaultdict(list)
    for row in rows:
        identity = tuple(row[key] for key in ('layer', 'scope', 'species', 'season', 'stratum', 'method', 'surveyed_area_m2'))
        groups[identity].append(row)
        if row['layer'] == 'herb' and row['role'] == 'restoration':
            grass[(row['plot_id'], row['batch_id'], row.get('measure'), *identity[:3], *identity[4:])].append(row)
    comparisons = []
    for group in groups.values():
        group.sort(key=lambda row: (row['date'], row['id']))
        for index, current in enumerate(group):
            if current['role'] != 'restoration':
                continue
            for earlier in group[:index]:
                if not current['match_group'] or current['match_group'] != earlier['match_group']:
                    if current['plot_id'] != earlier['plot_id']:
                        continue
                kind = None
                days = (date.fromisoformat(current['date']) - date.fromisoformat(earlier['date'])).days
                if earlier['role'] == 'reference' and days <= 30:
                    kind = 'matched_reference'
                elif (current['plot_id'] == earlier['plot_id'] and current['batch_id'] == earlier['batch_id']
                      and current.get('measure') == earlier.get('measure') and days > 0):
                    kind = 'fixed_plot_repeat'
                elif earlier['role'] == 'restoration' and current['batch_id'] and earlier['batch_id'] and current['batch_id'] != earlier['batch_id']:
                    if abs(current['batch_age_days'] - earlier['batch_age_days']) <= 30:
                        kind = 'matched_batch'
                if kind:
                    comparisons.append(comparison(current, earlier, kind, days))
            for later in group[index + 1:]:
                days = (date.fromisoformat(later['date']) - date.fromisoformat(current['date'])).days
                if days > 30:
                    break
                if later['role'] == 'reference' and current['match_group'] and current['match_group'] == later['match_group']:
                    comparisons.append(comparison(current, later, 'matched_reference', -days))
    for group in grass.values():
        group.sort(key=lambda row: (row['date'], row['id']))
        for previous, current in zip(group, group[1:]):
            if previous['season'] != current['season'] and previous['date'] < current['date']:
                days = (date.fromisoformat(current['date']) - date.fromisoformat(previous['date'])).days
                comparisons.append(comparison(current, previous, 'cross_season_repeat', days))
    return comparisons


def comparison(current, reference, kind, days):
    bare_overlap = None
    if (kind in ('cross_season_repeat', 'fixed_plot_repeat') and current.get('bare_geometry')
            and reference.get('bare_geometry')):
        with overlay() as space:
            bare_overlap = rounded(10000 * space.area(space.intersection(space.parse(current['bare_geometry']),
                                                                         space.parse(reference['bare_geometry']))))
    return {'kind': kind, 'unit_id': current['unit_id'], 'zone_id': current['zone_id'],
            'survey_id': current['id'], 'comparison_survey_id': reference['id'],
            'plot_id': current['plot_id'], 'comparison_plot_id': reference['plot_id'],
            'date': current['date'], 'comparison_date': reference['date'], 'date_difference_days': days,
            'comparison_age_difference_days': difference(current['batch_age_days'], reference['batch_age_days']),
            'batch_id': current['batch_id'], 'comparison_batch_id': reference['batch_id'],
            'layer': current['layer'], 'species': current['species'], 'season': current['season'], 'comparison_season': reference['season'],
            'source_ids': [current['source_id'], reference['source_id']],
            'cover_delta_pp': difference(current['cover_pct'], reference['cover_pct']),
            'target_cover_delta_pp': difference(current['target_cover_pct'], reference['target_cover_pct']),
            'target_cover_retention_pct': ratio(current['target_cover_pct'], reference['target_cover_pct'])
            if kind == 'cross_season_repeat' else None,
            'persistent_bare_m2': bare_overlap,
            'bare_delta_pp': difference(current['bare_pct'], reference['bare_pct']),
            'canopy_continuity_delta_pp': difference(current.get('canopy_continuity_pct'), reference.get('canopy_continuity_pct')),
            'survival_known_delta_pp': difference(current['survival_known_pct'], reference['survival_known_pct']),
            'alive_density_delta_per_ha': difference(current['alive_density_per_ha'], reference['alive_density_per_ha']),
            'regeneration_density_delta_per_ha': difference(current['regeneration_density_per_ha'], reference['regeneration_density_per_ha'])}


def target_results(targets, vegetation):
    by_unit_layer = defaultdict(list)
    for row in vegetation:
        if row['role'] == 'restoration':
            by_unit_layer[(row['unit_id'], row['layer'], row['scope'])].append(row)
    output = []
    for target in targets:
        if target['status'] != 'approved':
            continue
        minimum, maximum = target['min_value'], target['max_value']
        for row in by_unit_layer[(target['unit_id'], target['layer'], target['scope'])]:
            if row.get('measure') != target['measure']:
                continue
            if (target['scope'] == 'species' or target['metric'] == 'target_cover_pct') and row['species'] != target['species']:
                continue
            if target['effective_date'] and row['date'] < target['effective_date']:
                continue
            if target['metric'] == 'survival_pct':
                lower, upper = row['survival_lower_pct'], row['survival_upper_pct']
            else:
                lower = upper = row.get(target['metric'])
            status = 'insufficient'
            if lower is not None and (minimum is not None or maximum is not None):
                if (minimum is not None and upper < minimum) or (maximum is not None and lower > maximum):
                    status = 'outside_sample_threshold'
                elif (minimum is None or lower >= minimum) and (maximum is None or upper <= maximum):
                    status = 'within_sample_threshold'
                else:
                    status = 'unknown_individuals_affect_result'
            output.append({'target_id': target['id'], 'survey_id': row['id'], 'zone_id': row['zone_id'],
                           'unit_id': row['unit_id'], 'layer': row['layer'], 'metric': target['metric'],
                           'observed_lower': lower, 'observed_upper': upper, 'status': status})
    return output


def summary(app, data, params):
    zone = region(data, params.get('zone_id'), True)
    phase = choice(data['phases'], params.get('phase_id'), '期次', True)
    phase_id = phase['id'] if phase else None
    unit = choice(data['units'], params.get('unit_id'), '小班', True)
    if unit:
        if (zone and unit['zone_id'] != zone) or (phase_id and unit['phase_id'] != phase_id):
            raise ValueError('请选择同一分区和期次的小班')
        zone, phase_id = unit['zone_id'], unit['phase_id']

    def filter_rows(rows):
        return [row for row in rows if (not zone or row.get('zone_id') == zone)
                and (not phase_id or row.get('phase_id') == phase_id)
                and (not unit or row.get('unit_id') == unit['id'])]

    units = [unit] if unit else filter_rows(data['units'])
    zones = [z for z in data['zones'] if z['zone_id'] == zone] if unit else filter_rows(data['zones'])
    with overlay() as space:
        ledger, reconciliation, cross_measure = ledger_data(filter_rows(data['measurements']), space)
        rates = restoration_rates(filter_rows(data['scopes']), space)
    all_vegetation = vegetation_metrics(data)
    vegetation = filter_rows(all_vegetation)
    survey_ids = {row['id'] for row in vegetation}
    targets = filter_rows(data['targets'])
    evaluations = policy_evaluations(filter_rows(data['policy_metrics']))
    policies = [p for p in data['policies'] if (not zone or p.get('zone_id') in (None, zone))
                and (not unit or p.get('unit_id') in (None, unit['id']))
                and (not phase_id or p.get('phase_id') in (None, phase_id))]
    if evaluations:
        policies = [{**p, 'assessment_status': 'separate_records', 'evaluation_count': len(evaluations)}
                    if p['id'] == 'hj1272-a4' else p for p in policies]
    return {'schema_version': 1, 'mode': mode(app), 'sources': data['sources'], 'attachments': data.get('attachments', []),
            'policies': policies, 'policy_evaluations': evaluations,
            'phases': [p for p in data['phases'] if not phase_id or p['id'] == phase_id],
            'zones': zones, 'units': units, 'ledger': ledger, 'quantity_rollup': quantity_rollup(ledger), 'reconciliation': reconciliation,
            'cross_measure': cross_measure, 'targets': targets, 'target_results': target_results(targets, vegetation),
            'restoration_rates': rates,
            'design_targets': [r for r in data['design_targets'] if r['zone_id'] == zone] if unit
            else filter_rows(data['design_targets']), 'batches': filter_rows(data['batches']),
            'plots': filter_rows(data['plots']), 'surveys': [s for s in data['surveys'] if s['id'] in survey_ids],
            'vegetation': vegetation,
            'comparisons': [c for c in survey_comparisons(all_vegetation) if c['survey_id'] in survey_ids],
            'comparison_rules': {'contemporaneous_days': 30, 'batch_age_difference_days': 30,
                                 'matching_fields': ['layer', 'scope', 'species', 'season', 'stratum', 'method', 'surveyed_area_m2', 'match_group']},
            'archives': [a for a in data['archives'] if not phase_id or a.get('phase_id') == phase_id],
            'gaps': data['gaps']}


def handle_get(app, action, params):
    if action in ('attachments/download', 'attachments/verify', 'attachments/backup'):
        return verified_document(app, action, params, mode(app))
    if action == 'attachments':
        with app.db() as db:
            return {'mode': mode(app), 'attachments': list_attachments(app, db, params)}
    if action not in ('summary', '', 'units', 'records'):
        raise ValueError('未知的工程证据入口')
    with app.db() as db:
        data = get_data(db, base_data(app))
        if action != 'units':
            data['attachments'] = list_attachments(app, db, {})
            by_source = defaultdict(list)
            for attachment in data['attachments']:
                by_source[attachment['source_id']].append(attachment)
            data['sources'] = [{**item, 'attachments': by_source[item['id']]} for item in data['sources']]
    if action == 'records':
        return {'schema_version': 1, 'mode': mode(app), 'attachments': data['attachments'],
                'records': {k: data[k] for k in TABLES}}
    if action == 'units':
        zone = region(data, params.get('zone_id'), True)
        phase = choice(data['phases'], params.get('phase_id'), '期次', True)
        return {'units': [u for u in data['units'] if (not zone or u['zone_id'] == zone)
                          and (not phase or u['phase_id'] == phase['id'])]}
    return summary(app, data, params)


def handle_post(app, action, body):
    if not isinstance(body, dict):
        raise ValueError('录入内容须为 JSON 对象')
    if action == 'attachments':
        if body.get('mode') and body['mode'] != mode(app):
            raise ValueError('来源工作区与当前工作区不一致')
        prepared = decode_upload(body)
        seed = base_data(app)
        with app.db() as db:
            db.execute('BEGIN IMMEDIATE')
            data = get_data(db, seed)
            evidence = source(data, body.get('source_id'))
            item, added = save_attachment(db, evidence, prepared)
            if added:
                app.audit(db, 'engineering23_attachment', {'attachment': item, 'mode': mode(app)})
        return {'mode': mode(app), 'attachment': item, 'added': added}
    if action == 'import':
        records = body.get('records')
    elif action in TABLES:
        records = {action: [body]}
    else:
        raise ValueError('未知的工程录入入口')
    if not isinstance(records, dict) or not records or any(k not in TABLES or not isinstance(v, list) for k, v in records.items()):
        raise ValueError('导入 records 须由受支持的数据表与记录数组组成')
    if not 1 <= sum(len(items) for items in records.values()) <= 500:
        raise ValueError('每次须导入1至500条记录')
    if body.get('mode') and body['mode'] != mode(app):
        raise ValueError('来源工作区与当前工作区不一致')
    saved = []
    seed = base_data(app)
    with app.db() as db:
        db.execute('BEGIN IMMEDIATE')
        data = get_data(db, seed)
        for category in TABLES:
            row_ids = set()
            for row in records.get(category, []):
                if not isinstance(row, dict):
                    raise ValueError('每条录入须为 JSON 对象')
                row_id = identifier(row.get('id'))
                if row_id in row_ids:
                    raise ValueError(f'{category} 的编号 {row_id} 在本次导入中重复')
                if row_id.startswith('demo-') and mode(app) == 'work':
                    raise ValueError('演示编号仅可在演示工作区使用')
                row_ids.add(row_id)
                prior = next((p for p in data[category] if p['id'] == row_id), None)
                if prior and 'version' not in prior:
                    raise ValueError(f'{row_id} 为预置公开或演示证据，须新增本地编号')
                version = row.get('version', 0)
                if type(version) is not int or version != (prior['version'] if prior else 0):
                    raise ValueError(f'{row_id} 版本冲突，请重新加载本地记录')
                try:
                    record = validate(category, row, data)
                except ValueError as exc:
                    raise ValueError(f'{category}/{row_id}：{exc}') from exc
                if prior:
                    data[category].remove(prior)
                data[category].append({**record, 'version': version + 1})
                db.execute('INSERT OR REPLACE INTO engineering23_records VALUES(?,?,?,?)',
                           (category, row_id, version + 1, json.dumps(record, ensure_ascii=False, allow_nan=False)))
                saved.append({'category': category, 'id': row_id, 'version': version + 1})
                app.audit(db, 'engineering23_record', {'category': category, 'previous': prior, 'record': record,
                                                       'version': version + 1, 'mode': mode(app)})
        # A revised source, unit or sample definition must still support every dependent record.
        for category in TABLES:
            for record in data[category]:
                if 'version' in record:
                    normalized = validate(category, record, data)
                    if any(normalized.get(key) != value for key, value in record.items() if key != 'version'):
                        raise ValueError(f'{category}/{record["id"]} 的上游依据已变化，请同批更新关联记录')
    return {'mode': mode(app), 'saved': saved, 'count': len(saved),
            'updated_at': datetime.now(timezone.utc).isoformat()}
