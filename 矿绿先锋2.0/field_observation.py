"""Direct field observations for revegetation assessment."""
from collections import defaultdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json

import engineering23 as archive
from engineering_attachments import list_attachments
from engineering_geometry import overlay


TABLES = ('sources', 'plots', 'surveys')
ATTACHMENT_PREFIX = '/api/pro/field/attachments/'
OWN_DB = 'field23_records'
MEASURED_BASES = ('none', 'standing', 'known_cohort')


def field_url(attachment):
    url = attachment.get('download_url')
    return {**attachment, 'download_url': url.replace('/api/pro/engineering/attachments/', ATTACHMENT_PREFIX) if url else None}


def blank(value):
    return None if value == '' else value


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def geometry_key(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def load(db, seed):
    historic = archive.get_data(db, seed)
    db.execute(f'''CREATE TABLE IF NOT EXISTS {OWN_DB}(
        category TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(category, id))''')
    data = {'sources': historic['sources'], 'zones': historic['zones'], 'policies': historic['policies'],
            'units': [{k: row.get(k) for k in ('id','name','zone_id','geometry','geometry_stage','source_id')}
                      for row in historic['units'] if row.get('geometry')], 'plots': [], 'surveys': []}
    for plot in historic['plots']:
        data['plots'].append({**plot, 'role': 'reference' if plot['role'] == 'reference' else 'mine',
                              'legacy': True, 'version': None})
    by_plot = {p['id']: p for p in data['plots']}
    for item in historic['surveys']:
        plot = by_plot.get(item['plot_id'])
        if not plot:
            continue
        keys = ('id','plot_id','source_id','date','season','layer','species','scope','method','observer','cover_pct',
                'target_cover_pct','bare_pct','sampled_count','alive_count','dead_count','unknown_count',
                'regeneration_count','phenology','notes','community_type','canopy_continuity_pct')
        data['surveys'].append({**{key: item.get(key) for key in keys},
                                'effective_area_m2': item.get('surveyed_area_m2'),
                                'count_basis': 'standing' if item.get('sampled_count') is not None else 'none',
                                'support': support(plot), 'legacy': True, 'version': None})
    for category, row_id, version, body in db.execute(f'SELECT category,id,version,body FROM {OWN_DB} ORDER BY category,id'):
        data[category].append({**json.loads(body), 'version': version})
    return data


def support(plot):
    return {key: plot.get(key) for key in ('id','name','role','geometry','plot_area_m2','stratum','location_error_m',
            'zone_id','zone_relation','location_note','unit_id','unit_boundary_hash','source_id','source_version','match_group','version')}


def source_for_field(data, value):
    return archive.source(data, value, ('field',))


def normalize_plot(row, data):
    role = archive.option(row.get('role'), ('mine','reference'), '样方角色')
    zone_id = archive.region(data, row.get('zone_id'), True)
    zone = archive.choice(data['zones'], zone_id, '参考分区', True, key='zone_id')
    unit = archive.choice(data['units'], row.get('unit_id'), '已归档评估边界', True)
    if unit and (role == 'reference' or not unit['zone_id'] or (zone_id and unit['zone_id'] != zone_id)):
        raise ValueError('现场样方与所选评估边界须位于同一参考区；参照样方可用匹配组关联')
    if unit and not zone:
        zone_id = unit['zone_id']
        zone = archive.choice(data['zones'], zone_id, '参考分区', key='zone_id')
    note = archive.label(row.get('location_note'), '定位及归属说明', True)
    geometry = row.get('geometry')
    with overlay() as space:
        footprint = space.parse(geometry, area=not isinstance(geometry, dict) or geometry.get('type') != 'Point')
        if unit and not space.covers(space.parse(unit['geometry']), footprint):
            raise ValueError('样方必须位于所选已归档评估边界内')
        if zone is None:
            relation = 'unassigned'
        elif role == 'reference':
            relation = 'comparator'
        elif space.covers(space.parse(zone['geometry']), footprint):
            relation = 'inside_reference'
        else:
            relation = 'outside_reference'
            if not note:
                raise ValueError('该位置超出参考图示，请补登记位置与分区的依据或取消参考分区关联')
    evidence = source_for_field(data,row.get('source_id'))
    return {'id': archive.identifier(row.get('id')), 'name': archive.label(row.get('name'),'样方名称'),
            'role': role, 'zone_id': zone_id, 'zone_relation': relation, 'unit_id': unit['id'] if unit else None,
            'unit_boundary_hash': geometry_key(unit['geometry']) if unit else None, 'geometry': geometry,
            'source_id': evidence['id'], 'source_version': evidence.get('version'),
            'plot_area_m2': archive.number(row.get('plot_area_m2'),'样方面积 m²',.0001,1e8),
            'location_error_m': archive.number(row.get('location_error_m'),'定位误差 m',high=1000,optional=True),
            'stratum': archive.label(row.get('stratum'),'坡位、底材或群落分层'), 'location_note': note,
            'match_group': archive.label(row.get('match_group'), '复测及参照匹配组', True)}


def normalize_survey(row, data, prior):
    plot = archive.choice(data['plots'], row.get('plot_id'), '样方')
    footprint = prior['support'] if prior and prior['plot_id'] == plot['id'] else support(plot)
    source = source_for_field(data, row.get('source_id'))
    observed = archive.iso(row.get('date'),'观测日期')
    basis = archive.option(row.get('count_basis') or 'none', MEASURED_BASES, '个体计数口径')
    layer = archive.option(row.get('layer'), archive.LAYERS, '植被层次')
    method = archive.label(row.get('method'),'现场方法')
    scope = archive.option(row.get('scope'), ('layer','species'),'统计对象')
    species = archive.label(row.get('species'),'物种或群落对象')
    result = {'id':archive.identifier(row.get('id')), 'plot_id':plot['id'], 'source_id':source['id'],
              'source_version':source.get('version'), 'document_version':source['document_version'],
              'date':observed, 'season':archive.option(row.get('season'), ('spring','summer','autumn','winter'),'物候季节'),
              'layer':layer, 'scope':scope, 'species':species, 'method':method,
              'observer':archive.label(row.get('observer'),'调查人员或单位'), 'count_basis':basis,
              'effective_area_m2':archive.number(row.get('effective_area_m2'),'有效调查面积 m²',.0001,footprint['plot_area_m2']),
              'support':footprint, 'recorded_at':prior.get('recorded_at') if prior else stamp(), 'updated_at':stamp()}
    archive.unique(data, 'surveys', ('plot_id','date','layer','scope','species','method'), result)
    for name in ('cover_pct','target_cover_pct','bare_pct','canopy_continuity_pct'):
        result[name] = archive.number(row.get(name),name,high=100,optional=True)
    total, target = result['cover_pct'], result['target_cover_pct']
    if total is not None and target is not None and target > total:
        raise ValueError('目标植被盖度不能高于同层总盖度')
    if result['canopy_continuity_pct'] is not None and layer != 'tree':
        raise ValueError('林冠连续性只用于乔木层')
    result['community_type'] = archive.option(row.get('community_type') or 'unclassified',
                                     ('unclassified','pure','mixed','not_detected'),'物种组成记录')
    if result['community_type'] == 'not_detected' and target not in (None,0):
        raise ValueError('未检出目标种时，其目标盖度须为零或未取得')
    keys = ('sampled_count','alive_count','dead_count','unknown_count','regeneration_count')
    sampled, alive, dead, unknown, renewal = (archive.number(row.get(key),key,high=1e7,integer=True,optional=True) for key in keys)
    if basis == 'none' and any(v is not None for v in (sampled,alive,dead,unknown)):
        raise ValueError('填写已查个体时须选择现状计数或固定个体复查')
    if basis != 'none' and (None in (sampled,alive,dead,unknown) or sampled != alive + dead + unknown):
        raise ValueError('须填抽查、存活、死亡、未知四项，存活、死亡和未知之和等于抽查')
    result.update(zip(keys, (sampled,alive,dead,unknown,renewal)))
    if not any(v is not None for v in (sampled,renewal,total,target,result['bare_pct'],result['canopy_continuity_pct'])):
        raise ValueError('至少录入一项实际现场测量')
    if basis == 'known_cohort':
        cohort_start = archive.iso(row.get('cohort_start_date'),'固定个体起始记录日期')
        if cohort_start >= observed:
            raise ValueError('固定个体的初始记录日期须早于本次复查')
        cohort_evidence = source_for_field(data,row.get('cohort_source_id'))
        result.update(cohort_start_date=cohort_start, cohort_label=archive.label(row.get('cohort_label'),'固定个体清单或标识'),
                      cohort_source_id=cohort_evidence['id'], cohort_source_version=cohort_evidence.get('version'))
    else:
        result.update(cohort_start_date=None, cohort_label=None, cohort_source_id=None, cohort_source_version=None)
    result['notes'] = archive.label(row.get('notes'),'现场记录及困难说明',True)
    result['phenology'] = archive.label(row.get('phenology'),'物候与观测条件',True)
    return result


def match_unit(footprint, units):
    unit = units.get(footprint.get('unit_id'))
    if unit is None:
        return None, 'unassigned'
    key = footprint.get('unit_boundary_hash')
    if key is not None:
        return (unit['id'],'registered') if key == geometry_key(unit['geometry']) else (None,'boundary_changed')
    with overlay() as space:
        if space.covers(space.parse(unit['geometry']), space.parse(footprint['geometry'], area=False)):
            return unit['id'], 'legacy_checked'
    return None, 'boundary_changed'


def observation(row, units):
    footprint = row['support']
    unit_id, unit_status = match_unit(footprint,units)
    sampled, alive, dead, unknown = (row[k] for k in ('sampled_count','alive_count','dead_count','unknown_count'))
    known = alive + dead if alive is not None and dead is not None else None
    area = row['effective_area_m2']
    cohort = row['count_basis'] == 'known_cohort'
    return {**row, **{key:footprint.get(key) for key in ('role','zone_id','geometry','plot_area_m2','stratum','match_group',
                                                       'location_error_m','zone_relation','location_note')},
            'unit_id':unit_id, 'registered_unit_id':footprint.get('unit_id'), 'unit_match_status':unit_status,
            'plot_name':footprint['name'], 'plot_version':footprint['version'], 'plot_source_id':footprint['source_id'],
            'plot_source_version':footprint.get('source_version'),
            'sampled_count':sampled, 'known_count':known,
            'alive_density_per_ha':archive.ratio(alive,area,10000),
            'regeneration_density_per_ha':archive.ratio(row['regeneration_count'],area,10000),
            'known_alive_fraction_pct':archive.ratio(alive,known),
            'survival_known_pct':archive.ratio(alive,known) if cohort else None,
            'survival_lower_pct':archive.ratio(alive,sampled) if cohort else None,
            'survival_upper_pct':archive.ratio(alive+unknown,sampled) if cohort else None}


def comparisons(rows):
    fixed, references, output = defaultdict(list), defaultdict(list), []
    for row in rows:
        criteria = tuple(row.get(k) for k in ('layer','scope','species','stratum','method','effective_area_m2'))
        if row['role'] == 'reference' and row['match_group']:
            references[(row['match_group'], row['season'], criteria)].append(row)
        elif row['role'] == 'mine':
            fixed[(row['plot_id'], geometry_key(row['geometry']), criteria)].append(row)
    def together(current, previous, kind):
        return {'kind':kind, 'survey_id':current['id'], 'comparison_survey_id':previous['id'],
                'plot_id':current['plot_id'], 'comparison_plot_id':previous['plot_id'],
                'unit_id':current['unit_id'], 'zone_id':current['zone_id'], 'layer':current['layer'],
                'scope':current['scope'], 'species':current['species'], 'season':current['season'],
                'comparison_season':previous['season'], 'date':current['date'], 'comparison_date':previous['date'],
                'cover_delta_pp':archive.difference(current['cover_pct'],previous['cover_pct']),
                'target_cover_delta_pp':archive.difference(current['target_cover_pct'],previous['target_cover_pct']),
                'bare_delta_pp':archive.difference(current['bare_pct'],previous['bare_pct']),
                'source_ids':[current['source_id'],previous['source_id']]}
    for (_,_,criteria), group in fixed.items():
        group.sort(key=lambda row:(row['date'],row['id']))
        for previous, current in zip(group,group[1:]):
            if current['date'] > previous['date']:
                output.append(together(current,previous,'fixed_plot_repeat'))
        for current in group:
            group_id = current['match_group']
            if group_id:
                for previous in references[(group_id,current['season'],criteria)]:
                    if abs((date.fromisoformat(current['date'])-date.fromisoformat(previous['date'])).days) <= 30:
                        output.append(together(current,previous,'matched_reference'))
    return output


def visible_sources(data):
    spatial_sources = {unit['source_id'] for unit in data['units']}
    return [{**row,'evidence_role':'assessment_boundary'} if row['id'] in spatial_sources else row
            for row in data['sources'] if row['id'] in spatial_sources or row['kind'] in (
                'field','design_reference','policy','standard','historical_review','official_summary')]


def serialize_plot(plot, units):
    unit_id,status = match_unit(plot, units)
    return {**support(plot), 'unit_id':unit_id, 'registered_unit_id':plot.get('unit_id'),
            'unit_match_status':status, 'legacy':plot.get('legacy',False)}


def reference_zones(zones):
    return [{key:row[key] for key in ('zone_id','name','geometry','source_id','spatial_uncertainty_m')} for row in zones]


def overview(app, data, params):
    selected_zone = archive.region(data,params.get('zone_id'),True)
    unit = archive.choice(data['units'],params.get('unit_id'),'已有评估边界',True)
    plot = archive.choice(data['plots'],params.get('plot_id'),'样方',True)
    if unit and selected_zone and unit['zone_id'] != selected_zone:
        raise ValueError('评估边界和参考分区不匹配')
    if unit:
        selected_zone = unit['zone_id']
    after = archive.iso(params.get('from_date'),'起始日期',True)
    before = archive.iso(params.get('to_date'),'截止日期',True)
    if after and before and before < after:
        raise ValueError('截止日期不能早于起始日期')
    units = {row['id']:row for row in data['units']}
    def within(row):
        return (not selected_zone or row['zone_id'] == selected_zone) and (not unit or row['unit_id'] == unit['id'])
    all_rows = [observation(row,units) for row in data['surveys']
                if (not after or row['date'] >= after) and (not before or row['date'] <= before)]
    rows = [row for row in all_rows if within(row) and (not plot or row['plot_id'] == plot['id'])]
    rows.sort(key=lambda row:(row['date'],row['id']),reverse=True)
    plots = [serialize_plot(row,units) for row in data['plots']]
    ids = {row['id'] for row in rows}
    return {'schema_version':1,'mode':archive.mode(app), 'scope':{'zone_id':selected_zone,'unit_id':unit['id'] if unit else None,
            'plot_id':plot['id'] if plot else None,'from_date':after,'to_date':before},
            'zones':reference_zones(data['zones']), 'units':[u for u in data['units'] if not selected_zone or u['zone_id'] == selected_zone],
            'sources':data['sources'], 'attachments':data['attachments'],
            'plots':[row for row in plots if within(row) and (not plot or plot['id'] == row['id'])],
            'observations':rows, 'comparisons':[row for row in comparisons(all_rows) if row['survey_id'] in ids],
            'sample_extent':'结果适用于已调查样方及记录的面积；样方观测本身不能代表整个矿坑。',
            'gaps':[] if rows else [{'id':'field-evidence-needed','name':'当前范围待取得现场样方证据',
                    'detail':'录入实际位置和日期、样方及有效面积、分层物种与盖度、原始照片或调查表。'}]}


def handle_get(app, action, params):
    seed = archive.base_data(app)
    with app.db() as db:
        data = load(db,seed)
        data['sources'] = visible_sources(data)
        allowed = {source['id'] for source in data['sources']}
        filtered = {key:value for key,value in params.items() if key in ('source_id','attachment_id','version')}
        if action.startswith('attachments'):
            if filtered.get('source_id') and filtered['source_id'] not in allowed:
                raise ValueError('所选来源不属于现场观测证据范围')
            filtered['_source_ids'] = allowed
        if action in ('summary','','records','attachments'):
            enquiry = filtered if action == 'attachments' else {'_source_ids':allowed}
            data['attachments'] = [field_url(row) for row in list_attachments(app,db,enquiry)]
            by_source = defaultdict(list)
            for attachment in data['attachments']:
                by_source[attachment['source_id']].append(attachment)
            data['sources'] = [{**source,'attachments':by_source[source['id']]} for source in data['sources']]
    if action in ('attachments/download','attachments/verify','attachments/backup'):
        result = archive.handle_get(app,action,filtered)
        if action == 'attachments/verify':
            result['attachments'] = [field_url(row) for row in result['attachments']]
        return result
    if action == 'attachments':
        return {'mode':archive.mode(app),'attachments':data['attachments']}
    if action == 'records':
        plots = [{**support(row),'legacy':row.get('legacy',False)} for row in data['plots']]
        return {'schema_version':1,'mode':archive.mode(app),'attachments':data['attachments'],
                'records':{'sources':data['sources'],'plots':plots,'surveys':data['surveys']},
                'units':data['units'],'zones':reference_zones(data['zones'])}
    if action not in ('','summary'):
        raise ValueError('未知的现场观测入口')
    return overview(app,data,params)


def handle_post(app, action, body):
    if not isinstance(body,dict):
        raise ValueError('录入内容须为 JSON 对象')
    if body.get('mode') and body['mode'] != archive.mode(app):
        raise ValueError('来源工作区与当前工作区不一致')
    seed = archive.base_data(app)
    if action == 'attachments':
        with app.db() as db:
            source_for_field(load(db,seed),body.get('source_id'))
        result = archive.handle_post(app,action,body)
        return {**result,'attachment':field_url(result['attachment'])}
    records = body.get('records') if action == 'import' else {action:[body]}
    if (not isinstance(records,dict) or not records or any(key not in TABLES or not isinstance(rows,list)
                                                           for key,rows in records.items())):
        raise ValueError('只支持来源、样方和调查记录')
    if not 1 <= sum(len(rows) for rows in records.values()) <= 500:
        raise ValueError('每次须录入1至500条记录')
    saved = []
    with app.db() as db:
        db.execute('BEGIN IMMEDIATE')
        data = load(db,seed)
        for category in TABLES:
            seen = set()
            for row in records.get(category,[]):
                if not isinstance(row,dict):
                    raise ValueError('每条记录须为 JSON 对象')
                identifier = archive.identifier(row.get('id'))
                if identifier in seen:
                    raise ValueError(f'{category} 内的 {identifier} 重复')
                if identifier.startswith('demo-') and archive.mode(app) != 'demo':
                    raise ValueError('演示编号仅可在演示工作区使用')
                seen.add(identifier)
                prior = next((entry for entry in data[category] if entry['id'] == identifier),None)
                if prior and (prior.get('version') is None or prior.get('legacy') or (category == 'sources' and prior['kind'] != 'field')):
                    raise ValueError('公开出处和已有归档记录为只读；请使用新编号记录观测')
                version = row.get('version',0)
                if type(version) is not int or version != (prior['version'] if prior else 0):
                    raise ValueError(f'{identifier} 版本冲突，请重新读取记录')
                try:
                    if category == 'sources':
                        if row.get('kind','field') != 'field':
                            raise ValueError('此工作台仅新增现场证据来源')
                        record = archive.validate('sources',{**row,'kind':'field'},data)
                    elif category == 'plots':
                        record = normalize_plot(row,data)
                    else:
                        record = normalize_survey(row,data,prior)
                except ValueError as error:
                    raise ValueError(f'{category}/{identifier}：{error}') from error
                if prior:
                    data[category].remove(prior)
                data[category].append({**record,'version':version+1})
                table = 'engineering23_records' if category == 'sources' else OWN_DB
                db.execute(f'INSERT OR REPLACE INTO {table} VALUES(?,?,?,?)',
                           (category,identifier,version+1,json.dumps(record,ensure_ascii=False,allow_nan=False)))
                metadata = {'category':category,'id':identifier,'version':version+1}
                saved.append(metadata)
                app.audit(db,'field23_record',{**metadata,'record':record,'previous':prior,'mode':archive.mode(app)})
    return {'mode':archive.mode(app),'count':len(saved),'saved':saved}
