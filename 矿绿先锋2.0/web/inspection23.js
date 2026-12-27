import {zonePicker,gridSwitch,drawGrids,drawZones} from './regions.js';
import {drawMineBasemap, mineBasemap, photoFor} from './mine-basemap.js';

const base = '/api/pro/inspection/';
const html = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num = (value, digits = 2) => value == null ? '—' : Number(value).toFixed(digits);
const percent = value => value == null ? '—' : `${num(value * 100, 1)}%`;
const category = {increase:'增强候选', decrease:'减弱候选', unsupported:'缺测范围'};
const routeNames = {field_check:'现场复核', observe:'补充观测', reference:'对照斑块'};
const actions = {observe:'补充观测', field_check:'现场复核', revisit:'复访'};
const conclusions = {observed_change:'观察到候选变化', not_observed:'未观察到候选变化', uncertain:'证据不足'};
const outcome = {unknown:'无法判定', positive:'检出减弱变化', negative:'未检出减弱变化'};
const factors = {area:'面积', amplitude:'信号幅度', independent_repetition:'其他日期复现', date_match:'季节相近度', red_edge_support:'红边覆盖', direction_conflict:'反向变化'};
const phase = {spring:'春季',summer:'夏季',autumn:'秋季'};
const scope = {adjacent:'连续对照',fixed_2021_2025:'固定基期',published_latest_map:'最新地图',archived:'历史对照',archived:'历史对照',observation_gap:'待补时段',all_eligible_pairs:'自选对照'};
const routeRank = {field_check:0,observe:1,reference:2};
const today = () => new Date().toLocaleDateString('sv-SE');
const params = object => `?${new URLSearchParams(object)}`;
const featureKey = feature => feature.properties.occurrence_id;
const palette = {decrease:'#e98968',increase:'#64be8e',unsupported:'#a9b4c7'};
const option = (key, label, selected) => `<option value="${html(key)}"${selected === key ? ' selected' : ''}>${html(label)}</option>`;
const input = (name, label, {type='text', value='', required=true, extra=''}={}) =>
  `<label>${html(label)}<input name="${html(name)}" type="${type}" value="${html(value)}" ${required ? 'required' : ''} ${extra}></label>`;
const note = (name, label) => `<label>${label}<textarea name="${name}" rows="2" maxlength="1500" required></textarea></label>`;
const check = (name, label) => `<label class="inspect-check"><input name="${name}" type="checkbox" required>${label}</label>`;
const formStatus = () => '<p class="inspect-form-status" role="status"></p>';

function download(data, filename) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type:'application/geo+json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
}

const polygons = geometry => geometry.type === 'MultiPolygon' ? geometry.coordinates : [geometry.coordinates];

function renderMap(canvas, zone, features, selected, basemap, onPick) {
  if (!zone?.geometry) return;
  const outline = polygons(zone.geometry), points = outline.flat(2);
  const xs = points.map(point => point[0]), ys = points.map(point => point[1]);
  const centerX = (Math.max(...xs) + Math.min(...xs)) / 2, centerY = (Math.max(...ys) + Math.min(...ys)) / 2;
  const ratio = Math.cos(centerY * Math.PI / 180);
  const aspect = (Math.max(...ys) - Math.min(...ys)) / ((Math.max(...xs) - Math.min(...xs)) * ratio);
  canvas.height = Math.round(Math.max(340, Math.min(470, aspect * canvas.width + 90)));
  const scale = Math.min((canvas.width - 36) / ((Math.max(...xs) - Math.min(...xs)) * ratio),
                         (canvas.height - 36) / (Math.max(...ys) - Math.min(...ys)));
  const screen = ([x,y]) => [canvas.width/2 + (x-centerX)*scale*ratio, canvas.height/2 - (y-centerY)*scale];
  const ctx = canvas.getContext('2d');
  const path = geometry => {
    const result = new Path2D();
    for (const polygon of polygons(geometry)) for (const ring of polygon) {
      ring.forEach((point, index) => (index ? result.lineTo(...screen(point)) : result.moveTo(...screen(point))));
      result.closePath();
    }
    return result;
  };
  ctx.fillStyle = '#0a1929';
  ctx.fillRect(0,0,canvas.width,canvas.height);
  if (basemap.naturalWidth) {
    drawMineBasemap(ctx, basemap, screen);
    ctx.fillStyle = '#101c2740';
    ctx.fillRect(0,0,canvas.width,canvas.height);
  }
  drawZones(ctx,screen,zone.zone_id || zone.id,.9,false);
  drawGrids(ctx,screen,1.2);
  ctx.strokeStyle = '#ffe48b';
  ctx.lineWidth = 2;
  ctx.stroke(path(zone.geometry));
  const interactive = [];
  const order = [...features].sort((a,b) => Number(featureKey(a) === selected) - Number(featureKey(b) === selected));
  for (const feature of order) {
    const key = featureKey(feature), active = key === selected;
    const fill = palette[feature.properties.category];
    const geometry = path(feature.geometry);
    ctx.fillStyle = `${fill}${active ? 'cc' : '76'}`;
    ctx.fill(geometry,'evenodd');
    ctx.strokeStyle = active ? '#fff6a9' : fill;
    ctx.lineWidth = active ? 3 : 1;
    ctx.stroke(geometry);
    interactive.push([key, geometry]);
  }
  canvas.onclick = event => {
    const rect = canvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) * canvas.width / rect.width;
    const y = (event.clientY - rect.top) * canvas.height / rect.height;
    const found = interactive.toReversed().find(([, geometry]) => ctx.isPointInPath(geometry, x, y, 'evenodd'));
    if (found) onPick(found[0]);
  };
}

function reviewPanel(review, action) {
  const entries = review.events.map(event => `<li>${html(event.date)} · ${actions[event.action]}${event.legacy_finding ?
    ` · ${html(event.legacy_finding)}${event.reference_available ? ' · 原归档含参考资料' : ''}` :
    ` · ${html(event.observer)} · ${conclusions[event.conclusion]} · ${html(event.observation)} · ${html(event.evidence)}`}</li>`).join('');
  const available = review.field_checks_count ? Object.keys(actions) : ['observe','field_check'];
  const buttons = review.legacy_evidence ? '' : available.map(name => `<button type="button" data-action="review-action" data-id="${name}">${actions[name]}</button>`).join('');
  return `<div class="inspect-detail"><h3>${html(review.status_label)}</h3><p>复核范围　${review.unit_id ? html(review.unit_name || review.unit_id) : '整个分区'}</p>
    ${entries ? `<ol>${entries}</ol>` : ''}<div class="inspect-actions">${buttons}</div>
    ${action ? `<form data-form="review-update" class="inspect-form"><h4>${actions[action]}</h4><div class="inspect-fields">
      ${input('date','观察日期',{type:'date',value:today()})}${input('observer','观察人员')}
      <label>观察结论<select name="conclusion" required>${Object.entries(conclusions).map(([key,value]) => option(key,value,'uncertain')).join('')}</select></label>
    </div>${note('observation','观察现象与可见范围')}${note('evidence','照片、影像或样方资料编号')}<button type="submit">保存${actions[action]}</button>${formStatus()}</form>` : ''}</div>`;
}

function estimate(value, asPercent = false) {
  if (!value || value.estimate == null) return '—';
  const print = asPercent ? percent : num;
  const result = print(value.estimate);
  return value.ci95 ? `${result} [${print(value.ci95[0])}, ${print(value.ci95[1])}]` : `${result}（样本差异小，未估算区间）`;
}

function auditPanel(period, campaign, activeSample) {
  if (!period || period.status !== 'available') return '<p>请选择两期共同观测面积更大的时段进行随机抽查。</p>';
  if (!campaign) {
    const sizes = period.population_by_stratum;
    return `<p>在两期都有观测的区域随机抽取 100 米网格。每类至少选 2 块，只有 1 块时选取该块。</p>
      <form data-form="campaign-create" class="inspect-form"><div class="inspect-fields">${input('label','盲核编号或名称')}
      ${Object.entries({candidate:'减弱区域', no_candidate:'其他区域'}).map(([key,label]) => input(key, `${label}（${sizes[key]} 块）`,
        {type:'number',value:Math.min(2,sizes[key]),extra:`min="${Math.min(2,sizes[key])}" max="${sizes[key]}" step="1"`})).join('')}
      </div><button type="submit">随机抽取并登记样本</button>${formStatus()}</form>`;
  }
  const {samples, statistics} = campaign, result = statistics.estimates;
  const detail = activeSample ? `<form data-form="sample-update" class="inspect-form"><h4>盲判单元 ${html(activeSample.sample_unit_id)}</h4>
      <div class="inspect-fields">${input('date','判读日期',{type:'date',value:today()})}${input('observer','独立判读人')}
      <label>结论<select name="outcome">${['positive','negative','unknown'].map(key => option(key,outcome[key])).join('')}</select></label>
      ${input('person_hours','人时',{type:'number',extra:'min="0" step="0.01"'})}</div>
      <div class="inspect-fields">${input('reference_before_date','基期资料日期',{type:'date',value:period.before_date,required:false})}
      ${input('reference_after_date','评估期资料日期',{type:'date',value:period.after_date,required:false})}
      ${input('change_area_ha','独立勾画的减弱面积 ha',{type:'number',extra:`min="0" max="${activeSample.area_ha}" step="any"`,required:false})}
      ${input('missing_reason','无法核定时填写原因',{required:false})}</div>
      ${note('evidence','核查资料编号或位置')}
      ${check('independent','判读时未获得候选标签')}
      ${check('whole_unit_verified','核查资料覆盖该网格的全部有效范围')}
      <button type="submit">保存盲判记录</button>${formStatus()}</form>` : '';
  return `<p>${html(campaign.campaign.label)} · 减弱区域已判定 ${statistics.completed.candidate}/${statistics.selected.candidate} · 其他区域已判定 ${statistics.completed.no_candidate}/${statistics.selected.no_candidate} · 核验投入 ${num(statistics.person_hours)} 人时</p>
    <button type="button" data-action="blind">下载盲判工作单 GeoJSON</button>
    ${result ? `<p>格块查准率 ${estimate(result.precision,true)} · 查全率 ${estimate(result.recall,true)} · 漏检格块 ${estimate(result.missed_positive_units)} · 漏检减弱面积 ${estimate(result.missed_change_ha)} ha</p>` : `<p>${statistics.status === 'demonstration' ? '演示样本盲核' : '完成两类网格盲判后计算查准率、查全率和漏检面积。'}</p>`}
    <div class="inspect-scroll"><table><thead><tr><th>盲判单元</th><th>有效面积 ha</th><th>登记状态</th><th>盲判记录</th></tr></thead><tbody>
    ${samples.toSorted((a,b) => a.sample_unit_id.localeCompare(b.sample_unit_id)).map(sample => `<tr><td>${html(sample.sample_unit_id)}</td><td>${num(sample.area_ha)}</td><td>${sample.visits.length ? outcome[sample.visits.at(-1).outcome] : '未登记'}</td><td><button data-action="sample" data-id="${html(sample.id)}">登记</button></td></tr>`).join('')}
    </tbody></table></div>${detail}`;
}

function readForm(form) {
  return Object.fromEntries([...form.elements].filter(field => field.name).map(field =>
    [field.name, field.type === 'checkbox' ? field.checked : field.type === 'number' && field.value !== '' ? Number(field.value) : field.value]));
}

export async function mountInspection(view, api, isCurrent, route) {
  if (!document.getElementById('inspection-styles')) {
    const style = document.createElement('link');
    style.id = 'inspection-styles';
    style.rel = 'stylesheet';
    style.href = new URL('./inspection23.css', import.meta.url).href;
    document.head.append(style);
  }
  view.innerHTML = '<p role="status">正在读取斑块复核目录…</p>';
  const map = new Image();
  map.src = mineBasemap.url;
  const requestedUnit = route.params.get('unit_id');
  let [summary, field] = await Promise.all([api(base + 'summary'),
    requestedUnit ? api('/api/pro/field/summary') : null]);
  if (!isCurrent()) return;
  const requestedZone = route.params.get('zone_id');
  let zoneId = summary.zones.find(zone => zone.id === requestedZone)?.id ??
    summary.zones.find(zone => zone.id === 'south-w500-e3000')?.id ?? summary.zones[0]?.id;
  let unit = field?.units.find(row => row.id === requestedUnit && row.zone_id === zoneId);
  let periodId = route.params.get('period_id') ?? undefined;
  let product, patchDetail, selected, selectedReviewId, reviewDetail, selectedSampleId, reviewAction, campaign, error, pending = false, call = 0;
  const requestedFilter = route.params.get('filter');
  let filter = Object.hasOwn(routeNames, requestedFilter) ? requestedFilter : 'all';
  let dateMode = route.params.get('mode') === 'all' || (periodId && !summary.periods.some(row =>
    row.zone_id === zoneId && row.period_id === periodId)) ? 'all' : 'preset';
  const indexedPairs = new Map();
  const rowData = () => ({zone_id:zoneId,period_id:periodId});
  const currentZone = () => summary.zones.find(zone => zone.id === zoneId);
  const saveSelection = () => route.saveRoute({zone_id:zoneId, period_id:periodId ?? '', mode:dateMode, filter,
    ...(unit ? {unit_id:unit.id} : {})});
  const scopedPeriods = () => {
    const presets = summary.periods.filter(period => period.zone_id === zoneId);
    const presetById = new Map(presets.map(period => [period.period_id,period]));
    const rows = dateMode === 'all' ? (indexedPairs.get(zoneId) || []).map(row =>
      presetById.get(row.period_id) || {...row,status:'available',scopes:['all_eligible_pairs']}) : presets;
    return rows.toSorted((a,b) => b.after_date.localeCompare(a.after_date) || a.before_date.localeCompare(b.before_date));
  };
  const available = () => (product?.features || []).filter(feature => filter === 'all' || feature.properties.route === filter)
    .toSorted((a,b) => routeRank[a.properties.route] - routeRank[b.properties.route] ||
      (b.properties.priority_score ?? -1) - (a.properties.priority_score ?? -1));
  const redrawMap = () => {
    const canvas = view.querySelector('.inspect-map');
    if (canvas && isCurrent()) renderMap(canvas,unit || currentZone(),available(),selected,map,choosePatch);
  };
  map.onload = redrawMap;

  function renderPatchHistory() {
    const target = view.querySelector('[data-patch-history]');
    if (!target || !patchDetail?.history.length) return;
    target.innerHTML = `<details><summary>空间轨迹（${patchDetail.history.length} 次）</summary><ul>${patchDetail.history.map(row =>
      `<li><button type="button" data-action="historical" data-period="${html(row.period_id)}" data-id="${html(row.occurrence_id)}">${html(row.before_date)}—${html(row.after_date)} · ${num(row.area_ha)} ha</button></li>`).join('')}</ul></details>`;
  }

  async function choosePatch(id) {
    const feature = product?.features.find(row => featureKey(row) === id);
    if (!feature || !isCurrent()) return;
    if (!available().some(row => featureKey(row) === id)) {
      filter = 'all';
      saveSelection();
    }
    selected = id;
    patchDetail = null;
    error = '';
    render();
    const list = view.querySelector('.inspect-candidates');
    const active = list.querySelector('.inspect-active');
    const bounds = list.getBoundingClientRect(), row = active.getBoundingClientRect();
    if (row.top < bounds.top + list.querySelector('thead').offsetHeight || row.bottom > bounds.bottom) {
      list.scrollTop += row.top - bounds.top - list.querySelector('thead').offsetHeight;
    }
    const sequence = call;
    try {
      const detail = await api(base + 'patch' + params({...rowData(), id, version_id:feature.properties.version_id}));
      if (sequence !== call || selected !== id || !isCurrent()) return;
      patchDetail = detail;
      // Keep the focused candidate and any in-progress form edits while the history loads.
      renderPatchHistory();
    } catch (exception) {
      if (sequence !== call || selected !== id || !isCurrent()) return;
      error = exception.message;
      view.querySelector('.inspect-shell > .inspect-form-status').textContent = error;
    }
  }

  async function chooseReview(id) {
    if (!isCurrent()) return;
    selectedReviewId = id;
    reviewDetail = reviewAction = null;
    const sequence = call;
    try {
      const detail = await api(base + 'reviews/' + id);
      if (sequence !== call || selectedReviewId !== id || !isCurrent()) return;
      reviewDetail = detail;
    } catch (exception) {
      if (sequence !== call || selectedReviewId !== id || !isCurrent()) return;
      error = exception.message;
    }
    render();
  }

  async function loadPeriod() {
    const sequence = ++call;
    if (dateMode === 'all' && !indexedPairs.has(zoneId)) {
      const id = zoneId;
      product = patchDetail = selected = selectedReviewId = reviewAction = reviewDetail = selectedSampleId = campaign = null;
      render();
      try {
        const indexed = await api(base + 'pairs' + params({zone_id:id}));
        if (!isCurrent() || sequence !== call) return;
        indexedPairs.set(id,indexed.pairs);
      } catch (exception) {
        if (!isCurrent() || sequence !== call) return;
        error = exception.message;
        render();
        return;
      }
    }
    const periods = scopedPeriods();
    if (unit && unit.geometry_stage !== 'as_built') periodId = '';
    else if (periodId === undefined) periodId = periods.slice().sort((a,b) => b.after_date.localeCompare(a.after_date)).find(period => period.status === 'available')?.period_id ?? periods[0]?.period_id;
    else if (!periods.some(period => period.period_id === periodId)) periodId = '';
    saveSelection();
    product = patchDetail = selected = selectedReviewId = reviewAction = reviewDetail = selectedSampleId = campaign = null;
    error = '';
    render();
    if (!periodId) return;
    const chosenCampaign = !unit && summary.campaigns.find(row => row.period_id === periodId && !row.legacy_evidence);
    try {
      const [result, audit] = await Promise.all([api(base + 'patches' + params({...rowData(), ...(unit ? {unit_id:unit.id} : {})})),
        chosenCampaign ? api(base + 'campaigns/' + chosenCampaign.id) : null]);
      if (!isCurrent() || sequence !== call) return;
      product = result;
      campaign = audit;
    } catch (exception) {
      if (!isCurrent() || sequence !== call) return;
      error = exception.message;
    }
    render();
  }

  function render() {
    if (!isCurrent()) return;
    const currentList = view.querySelector('.inspect-candidates');
    const listScroll = currentList?.scrollTop ?? 0;
    const activeElement = document.activeElement;
    const listFocus = currentList?.contains(activeElement) ? activeElement.dataset.id : null;
    const controlFocus = view.contains(activeElement) ? activeElement.dataset.select : null;
    const period = product?.period;
    const photo=photoFor(period?.after_date) || mineBasemap;
    if(map.getAttribute('src')!==photo.url)map.src=photo.url;
    const metrics = product?.unit_summary ?? period;
    const periods = scopedPeriods();
    const feature = product?.features.find(row => featureKey(row) === selected);
    const props = feature?.properties;
    const reviews = summary.reviews.filter(review => review.period_id === periodId && (!unit || review.unit_id === unit.id));
    const historicalAudits = summary.campaigns.filter(row => row.period_id === periodId && row.legacy_evidence).length;
    const sample = campaign?.samples.find(row => row.id === selectedSampleId);
    view.innerHTML = `<section class="inspect-shell"><header><h1>斑块复核</h1>
      ${summary.mode === 'demo' ? '<p class="inspect-notice">演示工作区 · 模拟记录</p>' : ''}</header>
      <div class="inspect-controls"><label>评估分区<select data-select="zone">${summary.zones.map(zone => option(zone.id,zone.name,zoneId)).join('')}</select></label>
      ${summary.available_pair_count ? `<label>对照方式<select data-select="date-mode">${option('preset','常用时段与补测',dateMode)}${option('all','全部可比日期',dateMode)}</select></label>` : ''}
      <label>对照时段<select data-select="period" ${periods.length && (!unit || unit.geometry_stage === 'as_built') ? '' : 'disabled'}>${!periodId ? option('',periods.length ? '请选择对照时段' : '无可用时段','') : ''}${periods.map(row =>
        option(row.period_id,`${row.before_date}—${row.after_date} · ${phase[row.season]} · ${row.scopes.map(key => scope[key]).join('、')}`,periodId)).join('')}</select></label>
      <label>核查类型<select data-select="filter">${option('all','全部',filter)}${Object.entries(routeNames).map(([key,label]) => option(key,label,filter)).join('')}</select></label>
      ${period ? '<button type="button" data-action="export">下载本期 GeoJSON</button>' : ''}
      ${unit ? `<span>监测范围 · ${html(unit.name)}</span><button type="button" data-action="whole-zone">查看整个地块</button>` : ''}</div>
      <p role="status" class="inspect-form-status">${html(error || (dateMode === 'all' && !indexedPairs.has(zoneId) ? '正在查找可比影像…' : !periods.length ? (currentZone()?.eligible===false?'此地块按局部像元观测，盖度变化见分区评估。':'请切换地块或选择其他对照方式。') : !periodId ? (unit && unit.geometry_stage !== 'as_built' ? '此监测边界缺少竣工范围，可切换到整个地块查看斑块。' : '当前没有对应的对照时段，请从目录选择。') : !product ? '正在计算本期变化…' : ''))}</p>
      ${currentZone()?.eligible===false && !unit ? '<a class="sample-link" href="#xilutian?zone_id='+encodeURIComponent(zoneId)+'">查看局部观测 ↗</a>':''}
      ${metrics ? `<div class="inspect-metrics">${Object.entries({'共同有效面积':metrics.observed_ha,'增强候选':metrics.increase_candidate_ha,
        '减弱候选':metrics.decrease_candidate_ha,'其他已观测':metrics.other_observed_ha,'缺测面积':metrics.unsupported_ha}).map(([label,value]) =>
          `<div><span>${label}</span><strong>${num(value)} ${value == null ? '' : '<small>ha</small>'}</strong></div>`).join('')}</div>` : ''}
      <div class="inspect-main"><section class="inspect-panel"><h2>分区斑块图</h2><p>Sentinel-2 真彩底图 · ${photo.date}</p><canvas class="inspect-map" width="720" height="440" aria-label="设计参考区和当前斑块地图"></canvas>
        <div class="inspect-legend">${Object.entries(category).map(([key,label]) => `<span><i style="background:${palette[key]}"></i>${label}</span>`).join('')}<span>白线为${unit ? '监测边界' : '可计算边界'}</span></div></section>
      <section class="inspect-panel"><h2>核查清单<span class="panel-count">${available().length} 项</span></h2>${period?.status === 'insufficient_observations' ? '<p>两期共同观测面积低于分区陆地面积的 80%，请优先补测缺失区域。</p>' : ''}
      <div class="inspect-scroll inspect-candidates"><table><thead><tr><th>位置</th><th>面积 ha</th><th>核查类型</th><th>分值</th></tr></thead><tbody>${available().map(item => {
        const row = item.properties;
        return `<tr ${row.occurrence_id===selected ? 'class="inspect-active"' : ''}><td><button type="button" data-action="patch" data-id="${html(row.occurrence_id)}" title="本期斑块 ${html(row.occurrence_id)}">${category[row.category]} <small>${html(row.occurrence_id.slice(0,7))}</small></button></td><td>${num(row.area_ha)}</td><td>${routeNames[row.route]}</td><td>${num(row.priority_score,1)}</td></tr>`;
      }).join('')}</tbody></table>${!available().length ? '<p>当前筛选下暂无记录。</p>' : ''}</div></section></div>
      ${props ? `<section class="inspect-panel inspect-detail"><h2>${category[props.category]} · ${routeNames[props.route]}</h2>
        <p>斑块面积 ${num(props.area_ha)} 公顷</p>
        ${props.review_reasons.length ? `<p>${props.review_reasons.map(html).join('；')}</p>` : ''}
        ${props.priority_factors ? `<p>${Object.entries(props.priority_factors).map(([key,value]) => `${factors[key]} ${num(value,1)}`).join(' · ')}</p>` : ''}
        ${props.signals ? `<p>ΔMSAVI2 ${num(props.signals.msavi2.mean_delta,3)} · ΔNIRv ${num(props.signals.nirv.mean_delta,3)} · 其他日期同向变化 ${props.independent_repetitions.length} 组</p>` : ''}
        ${props.repeat_comparisons?.length ? `<details><summary>同季其他日期的观测</summary><ul>${props.repeat_comparisons.map(row =>
          `<li>${html(row.before_date)}—${html(row.after_date)} · 有效 ${percent(row.observed_fraction)} · 同向 ${percent(row.same_direction_fraction)} · 反向 ${percent(row.opposite_direction_fraction)}${row.shares_primary_overpass ? ' · 共用一次过境' : ''}</li>`).join('')}</ul></details>` : ''}
        <div data-patch-history></div>
        <form data-form="review-create" class="inspect-form">${unit ?
          `<input type="hidden" name="unit_id" value="${html(unit.id)}">` : props.unit_overlaps.length ?
          `<label>评估范围<select name="unit_id">${option('','设计参考区内斑块')}${props.unit_overlaps.map(row => option(row.unit_id,`${row.name || row.unit_id} · 相交 ${num(row.area_ha)} ha`)).join('')}</select></label>` : ''}
          <button type="submit">建立斑块复核记录</button>${formStatus()}</form></section>` : ''}
      <section class="inspect-panel"><h2>观测与复核记录</h2>${reviews.length ? `<div class="inspect-actions">${reviews.map(row => `<button data-action="open-inspection-review" data-id="${html(row.id)}">${html((row.occurrence_id || row.id).slice(0,8))} · ${html(row.status_label)}</button>`).join('')}</div>` : '<p>选取地图斑块，登记复核结果。</p>'}${reviewDetail ? reviewPanel(reviewDetail,reviewAction) : ''}</section>
      <section class="inspect-panel"><h2>减弱区与其他区域随机抽查</h2>${unit ? '<p>切换到整个分区开展随机抽查。</p>' :
        (historicalAudits ? `<p>存档含 ${historicalAudits} 份历史抽查记录。本期统计光谱减弱区域。</p>` : '') + auditPanel(period,campaign,sample)}</section></section>`;
    zonePicker(view.querySelector('[data-select="zone"]'));
    gridSwitch(view.querySelector('.inspect-controls'),redrawMap);
    renderPatchHistory();
    // The map height determines the adjacent list's viewport on desktop.
    redrawMap();
    const list = view.querySelector('.inspect-candidates');
    list.scrollTop = listScroll;
    if (listFocus) list.querySelector(`[data-id="${CSS.escape(listFocus)}"]`)?.focus({preventScroll:true});
    if (controlFocus) view.querySelector(`[data-select="${CSS.escape(controlFocus)}"]`)?.focus({preventScroll:true});
  }

  view.onchange = async event => {
    const element = event.target;
    if (element.dataset.select === 'zone') {
      zoneId = element.value;
      unit = null;
      periodId = undefined;
      await loadPeriod();
    }
    if (element.dataset.select === 'date-mode') {
      dateMode = element.value;
      await loadPeriod();
    }
    if (element.dataset.select === 'period') {
      periodId = element.value;
      await loadPeriod();
    }
    if (element.dataset.select === 'filter') {
      filter = element.value;
      if (!available().some(row => featureKey(row) === selected)) selected = patchDetail = null;
      saveSelection();
      render();
    }
    if (element.form?.dataset.form === 'sample-update' && element.name === 'outcome') {
      const unknown = element.value === 'unknown';
      for (const name of ['independent','whole_unit_verified']) element.form.elements[name].required = !unknown;
    }
  };
  view.onclick = async event => {
    const button = event.target.closest('button[data-action]');
    if (!button || !isCurrent()) return;
    const {action,id,period} = button.dataset;
    if (action === 'patch') return choosePatch(id);
    if (action === 'whole-zone') {
      unit = null;
      if (!periodId) periodId = undefined;
      await loadPeriod();
    }
    if (action === 'historical') {
      periodId = period;
      if (!scopedPeriods().some(row => row.period_id === period)) dateMode = 'preset';
      await loadPeriod();
      if (periodId === period) await choosePatch(id);
    }
    if (action === 'open-inspection-review') return chooseReview(id);
    if (action === 'review-action') { reviewAction = id; render(); }
    if (action === 'sample') { selectedSampleId = id; render(); }
    if (action === 'export') download(product,`复核斑块-${periodId}.geojson`);
    if (action === 'blind') {
      const id = campaign.campaign.id, period = periodId;
      try {
        const frame = await api(base + 'campaigns/' + id + '/blind');
        if (isCurrent() && period === periodId) download(frame,`盲核样本-${period}.geojson`);
      } catch (exception) {
        if (!isCurrent() || period !== periodId) return;
        error = exception.message;
        render();
      }
    }
  };
  view.onsubmit = async event => {
    const form = event.target;
    if (!form.dataset.form || !isCurrent()) return;
    event.preventDefault();
    if (pending) return;
    pending = true;
    const requestPeriod = periodId;
    const state = form.querySelector('button[type="submit"]');
    state.disabled = true;
    try {
      const values = readForm(form);
      let selectAfter;
      if (form.dataset.form === 'review-create') {
        const props = product.features.find(row => featureKey(row) === selected).properties;
        const review = await api(base + 'reviews',{...rowData(),...values,occurrence_id:props.occurrence_id,version_id:props.version_id});
        selectAfter = review.id;
      } else if (form.dataset.form === 'review-update') {
        const review = reviewDetail;
        await api(base + 'reviews/' + review.id,{...values,version:review.version,action:reviewAction});
        selectAfter = review.id;
      } else if (form.dataset.form === 'campaign-create') {
        await api(base + 'campaigns',{...rowData(),label:values.label,counts:{candidate:values.candidate,no_candidate:values.no_candidate}});
      } else if (form.dataset.form === 'sample-update') {
        const sample = campaign.samples.find(row => row.id === selectedSampleId);
        await api(base + 'samples/' + sample.id,{...values,version:sample.version});
      }
      if (!isCurrent() || periodId !== requestPeriod) return;
      const activePatch = selected;
      summary = await api(base + 'summary');
      if (!isCurrent() || periodId !== requestPeriod) return;
      await loadPeriod();
      if (activePatch) await choosePatch(activePatch);
      if (selectAfter) await chooseReview(selectAfter);
      render();
    } catch (exception) {
      if (form.isConnected) form.querySelector('.inspect-form-status').textContent = exception.message;
    } finally {
      state.disabled = false;
      pending = false;
    }
  };
  await loadPeriod();
}
