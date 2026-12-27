import {zonePicker,gridSwitch,drawGrids,rasterProjection} from './regions.js';
import {mountSamples} from './local-samples.js';
import {mountPhenology} from './phenology23.js';

const endpoint = '/api/pro/remote/';
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]));
const num = (value, digits=2) => value == null ? '—' : Number(value).toFixed(digits);
const percent = (value, digits=1) => value == null ? '—' : num(value, digits) + '%';
const options = items => items.map(([id, name]) => '<option value="' + esc(id) + '">' + esc(name) + '</option>').join('');
const table = (head, rows) => '<div class="remote-table"><table><thead><tr>' +
  head.map(value => '<th scope="col">' + esc(value) + '</th>').join('') + '</tr></thead><tbody>' +
  rows.map(row => '<tr>' + row.map(value => '<td>' + esc(value) + '</td>').join('') + '</tr>').join('') +
  '</tbody></table></div>';
const detail = (name, content) => '<details><summary>' + esc(name) + '</summary>' + content + '</details>';
const metric = (label, value, unit = 'ha') => '<div><span>' + esc(label) + '</span><strong>' +
  (value == null ? '—' : (unit === 'pp' && value > 0 ? '+' : '') + num(value) + ' <small>' + unit + '</small>') + '</strong></div>';
const area = value => value == null ? '—' : num(value) + ' ha';
const mapColors = [[116,128,138,255], [78,177,110,255], [235,122,92,255], [211,205,165,255]];
const query = request => new URLSearchParams(request).toString();
const styles = `<style>
.remote23 {display:grid;gap:1rem}
.remote23 h2,.remote23 h3,.remote23 p {margin:.3rem 0 .7rem}
.remote23 fieldset {border:1px solid var(--line,#8795a155);border-radius:8px;padding:.8rem 1rem;min-width:0}
.remote23 fieldset legend {font-weight:650;padding:0 .45rem}
.remote23 label {display:inline-grid;gap:.3rem;font-size:.9rem}
.remote23 select,.remote23 button {min-height:2.15rem}
.remote23 .remote-tools,.remote23 .remote-legend {display:flex;flex-wrap:wrap;align-items:end;gap:.65rem 1rem}
.remote23 .remote-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,350px),1fr));gap:1rem;align-items:start}
.remote23 .remote-metrics {display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:.6rem}
.remote23 .remote-metrics div {padding:.65rem;border:1px solid var(--line,#8795a155);border-radius:6px}
.remote23 .remote-metrics span,.remote23 .remote-metrics strong {display:block}
.remote23 .remote-metrics span,.remote23 .remote-note {font-size:.84rem}
.remote23 .remote-metrics strong {font-size:1.25rem}
.remote23 .remote-table {overflow-x:auto;max-width:100%}
.remote23 table {font-size:.83rem;width:100%;border-collapse:collapse}
.remote23 td,.remote23 th {text-align:left;padding:.45rem .55rem;border-bottom:1px solid var(--line,#8795a155)}
.remote23 td {font-variant-numeric:tabular-nums}
.remote23 details {border-top:1px solid var(--line,#8795a155);padding:.65rem 0}
.remote23 summary {cursor:pointer;font-weight:650}
.remote23 canvas {display:block;width:100%;height:auto;background:#172833;border-radius:.5rem;margin:.5rem 0}
.remote23 .remote-legend {align-items:center;font-size:.82rem}
.remote23 .remote-legend span {display:inline-flex;align-items:center;gap:.35rem}
.remote23 .remote-legend i {display:inline-block;width:.8rem;height:.8rem;border-radius:2px}
.remote23 .remote-histogram {display:grid;grid-template-columns:70px 1fr 54px;gap:.25rem .5rem;align-items:center;font-size:.82rem}
.remote23 .remote-histogram span:nth-child(3n) {text-align:right}
.remote23 progress {width:100%;height:.65rem;accent-color:#67a682}
</style>`;

function drawMap(canvas, data, layer) {
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#0a1929';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (!data.width || !data.layers?.[layer]) return;
  const raster = document.createElement('canvas');
  raster.width = data.width;
  raster.height = data.height;
  const rc = raster.getContext('2d');
  const image = rc.createImageData(data.width, data.height);
  const src = atob(data.layers[layer]);
  for (let i = 0; i < src.length; i++) {
    const cell = src.charCodeAt(i);
    if (cell === 255) continue;
    if (layer === 'change') {
      image.data.set(mapColors[cell], i * 4);
    } else {
      const shade = cell / 100;
      image.data.set(cell === 254 ? mapColors[0] :
        [Math.round(174 - 120 * shade), Math.round(126 + 75 * shade), Math.round(77 + 31 * shade), 255], i * 4);
    }
  }
  rc.putImageData(image, 0, 0);
  const scale = Math.min((canvas.width - 34) / data.width, (canvas.height - 40) / data.height);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(raster, (canvas.width - data.width * scale) / 2, (canvas.height - data.height * scale) / 2,
    data.width * scale, data.height * scale);
  const metres = data.width >= 35 ? 100 : 30;
  ctx.strokeStyle = '#e8f2f4';
  ctx.fillStyle = '#e8f2f4';
  ctx.font = '14px system-ui';
  ctx.beginPath();
  const w=data.width*scale,h=data.height*scale;
  if(data.corners_wgs84){
    const x=(canvas.width-w)/2,y=(canvas.height-h)/2;
    const frame=new Path2D();
    frame.rect(x,y,w,h);
    ctx.save();ctx.clip(frame);
    drawGrids(ctx,rasterProjection(data.corners_wgs84,x,y,w,h),1.15);
    ctx.restore();
  }
  ctx.moveTo(18, canvas.height - 14);
  ctx.lineTo(18 + metres * scale / 10, canvas.height - 14);
  ctx.stroke();
  ctx.fillText(metres + ' m', 18, canvas.height - 19);
  ctx.fillText('↑ 北', canvas.width - 50, 21);
}

function histogram(observation, thresholds) {
  if (!observation) return '';
  const bins = observation.bins_ha;
  const max = Math.max(.01, ...bins);
  return '<div class="remote-histogram">' + bins.map((value, i) =>
    '<span>' + thresholds[i] + '–' + thresholds[i + 1] + '%</span><progress max="' + max +
    '" aria-label="覆盖度区间 ' + thresholds[i] + ' 到 ' + thresholds[i + 1] + '%" value="' + value +
    '"></progress><span>' + num(value) + '</span>').join('') + '</div>';
}

function sceneDetails(zone, methods) {
  return table(['过境日期', '方法', '有效 ha', '缺测 ha', '低覆盖 ha', 'P10 %', 'P50 %', 'P90 %', '均值 %'],
    zone.observations.flatMap(scene => Object.entries(scene.methods).map(([method, m]) =>
      [scene.date, methods[method] || '晴空 NDVI', num(m.valid_ha), num(m.missing_ha),
        num(m.low_cover_ha), num(m.p10), num(m.p50), num(m.p90), num(m.mean)])));
}

function qualityDetails(zone) {
  return table(['过境日期', '影像缺测 ha', '观测角度缺失 ha', '反射率超出范围 ha', '角度超出范围 ha',
    '模型极端值 ha', '边界外／无影像 ha'], zone.observations.map(scene => {
    const q = scene.quality_ha;
    return [scene.date, num(q.source_unusable), num(q.geometry_unresolved), num(q.outside_reflectance_domain),
      num(q.outside_angle_domain), num(q.extreme_output_rejected), num(scene.outside_source_ha)];
  }));
}

function phenologyDetails(zone) {
  const labels = {spring:'春末', summer:'盛夏', autumn:'秋季'};
  return table(['序列', '日期', '共同观测面积 ha', '均值 %', 'P10 %', 'P50 %', 'P90 %'],
    [...Object.entries(zone.phenology.by_season).map(([key, v]) => [labels[key], v]),
      ...Object.entries(zone.phenology).filter(([k]) => /^\d{4}$/.test(k))]
      .flatMap(([name, v]) => v.series.map(row => [name, row.date, num(v.common_ha),
        num(row.mean), num(row.p10), num(row.p50), num(row.p90)])));
}

function layersDetails(zone) {
  return '<p class="remote-note">按坡度、坡向和坡位比较盖度变化。土壤分区取自 2018 年调查范围。</p>' +
    table(['分层维度', '层', '范围 ha', '两期共同 ha', '覆盖变化 pp', '增加 ha', '损失 ha', '地形校正与端点差 pp'],
    zone.strata.map(s => [s.dimension, s.label, num(s.scope_ha), num(s.snap.common_ha), num(s.snap.delta.mean),
      num(s.snap.gain_ha), num(s.snap.loss_ha), num(s.topographic_difference?.mean_pp)]));
}

function landsatDetails(zone) {
  const rows = zone.cross_sensor_clcd?.flatMap(item => item.class_agreement.map(row =>
    [item.year, item.sentinel_date, item.scope_pixels, item.comparable_pixels, row.label,
      percent(row.precision == null ? null : row.precision * 100),
      percent(row.recall == null ? null : row.recall * 100)]));
  return '<p class="remote-note">按 30 米网格对照年度地类。有效面积达到 80% 的网格参与比较，盖度达到 30% 计为植被。</p>' +
    (rows ? table(['CLCD 年份', 'Sentinel 日期', '范围像元', '参与比较', '对照类', '一致性查准', '一致性查全'], rows) : '该区域暂无年度地类图。');
}

function referencesView(reference) {
  const purpose = {clcd:'年度地类', terrain:'地形与坡向', landcover_background:'植被类型', substrate_background:'土壤调查'};
  const sources = Object.entries(reference.sources || {}).map(([key,source]) =>
    '<li>' + esc(purpose[key] || '参考资料') + '　<a href="' + esc(source.url) + '" target="_blank" rel="noopener noreferrer">' +
    esc(source.title) + '</a>' + (source.attribution ? '<br><small>' + esc(source.attribution) + '</small>' : '') + '</li>');
  return '<ul>' + sources.join('') + '</ul>';
}

function remaining(zone) {
  const p = zone.persistence;
  const directions = Object.entries({gain:'增绿候选', loss:'减绿候选'});
  const rows = directions.map(([key, name]) => {
    const x = p[key];
    return [name, num(x.summer_candidate_ha), num(x.three_season_observed_ha),
      num(x.three_season_unknown_ha), num(x.all_three_retained_ha),
      percent(x.all_three_retention_pct)];
  });
  const future = directions.flatMap(([key, name]) => p[key].future_summer.map(x =>
    [name, x.date, num(x.observed_ha), num(x.unknown_ha), num(x.retained_ha), percent(x.retention_pct)]));
  return '<p class="remote-note">保持率为盛夏盖度变化达到 10 个百分点的区域中，春夏秋三季变化同向的面积占比，统计范围为三季共同观测区。</p>' +
    table(['起始类型', '盛夏候选 ha', '三季可核 ha', '三季缺测 ha', '三季同向 ha', '保持率'], rows) +
    (future.length ? table(['起始类型', '后续同季', '可核 ha', '缺测 ha', '仍保持 ha', '保持率'], future) : '');
}

function compareDetails(pair, methods) {
  return table(['方法', '共同 ha', '前均值 %', '后均值 %', '变化 pp', '变化 P10/P50/P90 pp', '增加 ha', '损失 ha'],
    Object.entries(pair.methods).map(([key, x]) => [methods[key] || key, num(x.common_ha), num(x.before.mean),
      num(x.after.mean), num(x.delta.mean), [x.delta.p10, x.delta.p50, x.delta.p90].map(v => num(v)).join(' / '),
      num(x.gain_ha), num(x.loss_ha)]));
}

function differenceDetails(pair, methods) {
  const names = {snap_vs_ndvi:[methods.snap, methods.ndvi],
    terrain_vs_ndvi:[methods.terrain_ndvi, methods.ndvi], terrain_vs_snap:[methods.terrain_ndvi, methods.snap]};
  return '<p class="remote-note">地形校正前后的盖度差与变化类别转换面积</p>' +
    table(['方法对照', '双方共同 ha', '变化差均值 pp', '变化绝对差均值 pp', '变化差 RMSE pp', '增损分类分歧 ha'],
      Object.entries(pair.method_difference).map(([key, d]) => [names[key].join(' 对 '), num(d.common_ha),
        num(d.mean_pp), num(d.mae_pp), num(d.rmse_pp), num(d.disagreement_ha)]));
}

function csvDownload(rows, name) {
  const fields = Object.keys(rows[0]);
  const safe = value => '"' + String(value ?? '').replaceAll('"', '""') + '"';
  const payload = '\ufeff' + [fields.join(','), ...rows.map(row => fields.map(field => safe(row[field])).join(','))].join('\r\n');
  const url = URL.createObjectURL(new Blob([payload], {type:'text/csv;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function validationView(result, methods) {
  const accuracy = result.change_accuracy.map(row => [row.label,
    percent(row.precision == null ? null : row.precision * 100), percent(row.recall == null ? null : row.recall * 100)]);
  const errors = Object.entries(result.cover_errors).flatMap(([key, rows]) => rows.map(row => [
    methods[key], row.stratum, row.n, row.n_spatial_blocks, num(row.bias_pp), num(row.mae_pp), num(row.rmse_pp),
    row.interval95_pp ? ['bias','mae','rmse'].map(k => row.interval95_pp[k].map(v => num(v)).join('–')).join(' / ') : '—',
  ]));
  const matched = Object.values(result.matched_method_errors || {}).flatMap(pair => {
    const label = Object.keys(pair).map(key => methods[key]).join(' 对 ');
    return Object.entries(pair).map(([key, row]) => [
      label, methods[key], row.n, num(row.bias_pp), num(row.mae_pp), num(row.rmse_pp)]);
  });
  return '<p>' + esc(result.status) + ' · 纳入 ' + result.matched_samples + '，排除 ' + result.excluded.length + '。</p>' +
    table(['方法', '层', '匹配观测', '空间块', '偏差 pp', 'MAE pp', 'RMSE pp', '95% 区间（同序）'], errors) +
    '<p class="remote-note">' + esc(result.interval_method) + '</p>' +
    detail('同一批独立参考上的方法误差', table(['比较', '方法', '共同配对', '偏差 pp', 'MAE pp', 'RMSE pp'], matched)) +
    table(['变化类别', '样本查准', '样本查全'], accuracy) +
    (result.change_area_estimate ? table(['变化类别', '图上面积 ha', '误分类改正 ha', '95% 区间 ha'],
      result.change_area_estimate.area.map(x => [x.class, num(x.mapped_ha), num(x.adjusted_ha),
        x.interval95_ha ? x.interval95_ha.map(v => num(v)).join('–') : '—'])) :
      '<p class="remote-note">补齐本次双期样本后计算误分类校正面积。</p>') +
    (result.excluded.length ? detail('排除明细', table(['CSV 行', '样本 ID', '原因'],
      result.excluded.map(row => [row.row, row.sample_id, row.reason]))) : '');
}

function coveragePanel(c) {
  if (!c) return '';
  const source = {s2:'Sentinel-2 L2A','hls-l30':'HLS L30 v2.0','hls-s30':'HLS S30 v2.0'};
  const anchor = (file,label) => '<a download href="'+endpoint+file+'">'+label+' ↓</a>';
  return '<details class="campaign"><summary>卫星过境与下载记录　'+esc(c.start)+' — '+esc(c.end)+'</summary>'+
    '<p class="remote-note">过境按卫星和轨道去重，矿区内至少有一个有效像元计为有效景。S30 与 Sentinel-2 部分过境重合。</p>'+
    table(['数据源','目录记录','过境','已取得','其中已有','有效景数','缺失'],Object.entries(c.sources).map(([k,v])=>
      [source[k],v.products,v.passes,v.downloaded,v.reused,v.usable,v.missing]))+
    '<h3>逐年过境与有效影像</h3><p class="remote-note">过境 / 已取得 / 有效 / 缺失（景）</p>'+
    table(['年份',...Object.values(source)],Object.entries(c.annual_counts).map(([year,counts])=>
      [year,...Object.keys(source).map(key=>{const r=counts[key];return [r.passes,r.downloaded,r.usable,r.missing].join(' / ');})]))+
    '<div class="remote-tools">'+anchor('passes.csv','逐景清单 CSV')+anchor('passes.json','分区观测明细')+
    anchor('catalogue.json','原始目录')+anchor('assessment.json','年度统计')+'</div>'+
    '<p class="remote-note">HLS 绿度序列统计至 '+esc(c.end)+'，年度地类更新至 2025 年。</p>'+
    table(['参考产品','年份','版本'],c.products.map(v=>[v.name,v.period,v.version]))+'</details>';
}

function annualPanel(series) {
  if (!series) return '';
  const d=series.comparison;
  return '<details class="campaign"><summary>2021—2025 盛夏多景对照　'+num(d.delta.mean)+' pp · '+num(d.common_ha)+' ha 共同范围</summary>'+
    '<p class="remote-note">每年 7 月 1 日至 8 月 15 日，每个位置取至少两次有效观测的盖度中位数。年均盖度按当年有效范围统计，跨年变化取两年共同观测区。</p>'+
    table(['年','分区有效景','盖度均值 %','有效 ha','L30 · 景 / NDVI','S30 · 景 / NDVI'],series.annual.map(v=>
      [v.year,v.days,num(v.snap.mean),num(v.ha),...Object.values(v.hls).map(h=>h.n+' / '+num(h.ndvi,3))]))+
    '<div class="remote-tools">盛夏合成图（GeoTIFF）'+series.annual.map(v=>
      '<a download href="'+endpoint+'summer_'+esc(v.year)+'.tif">'+esc(v.year)+' ↓</a>').join('')+'</div></details>';
}

export async function mountRemote(view, api, isCurrent, route) {
  view.innerHTML = '<p role="status">正在加载矿区卫星影像…</p>';
  let study;
  let units;
  try {
    [study, units] = await Promise.all([api(endpoint + 'summary'),
      api('/api/pro/field/summary')]);
  } catch (error) {
    if (isCurrent()) view.textContent = error.message;
    return;
  }
  if (!isCurrent()) return;
  study.methods = {...study.methods, terrain_ndvi:'地形校正 NDVI 法', ndvi:'固定端点 NDVI 法'};
  view.innerHTML = styles + `<section class="remote23">
    <header><h2>植被盖度与变化</h2></header>
    ${coveragePanel(study.coverage)}
    <div class="remote-filters">
      <div class="remote-tools">
        <label>评估范围<select data-r="zone"></select></label>
        <div data-r="dates"></div>
      </div>
      <details class="remote-upload"><summary>上传评估边界</summary><div class="remote-tools">
        <label>选择 GeoJSON 文件<input type="file" accept=".geojson,.json" data-r="geometry"></label>
        <button data-r="upload" type="button">按边界计算</button></div>
      </details><p data-r="notice" role="status"></p>
    </div>
    <section data-r="result"></section>
    <fieldset data-r="verification"><legend>实测盖度核验</legend>
      <p class="remote-note">已有同期样本 ${study.reference.independent_pairs} 个。按抽样表记录每个 10 米网格的实测盖度或正射影像判读值，上传后查看估测误差。</p>
      <div class="remote-tools"><label>每类抽样数<input type="number" min="2" max="200" value="24" data-r="size"></label>
      <label>随机种子<input type="number" min="0" max="4294967295" value="20261208" data-r="seed"></label>
      <button type="button" data-r="plan">下载分层抽样表</button>
      <label>实测或正射判读 CSV<input type="file" accept=".csv" data-r="csv"></label>
      <label><span><input type="checkbox" data-r="designed"> 样本来自上方抽样计划</span></label>
      <button type="button" data-r="verify">计算并保存误差</button></div>
      <p class="remote-note" data-r="verify-window"></p>
      <p class="remote-note">两期核验填写前后两次盖度和实测日期。单期核验填写日期、盖度和经纬度。请注明测量方式及资料编号。</p>
      <div data-r="validation" aria-live="polite"></div>
    </fieldset>
    <details data-r="phenology"><summary>植被三分类与季节变化</summary><section data-r="phenology-body"></section></details>
    ${detail('影像与参照资料来源', referencesView(study.reference))}
  </section>`;
  const at = name => view.querySelector('[data-r="' + name + '"]');
  at('phenology').addEventListener('toggle', () => {
    if (isCurrent() && at('phenology').open && !at('phenology-body').childElementCount) {
      mountPhenology(at('phenology-body'), api, isCurrent).then(() => {
        if (isCurrent() && at('phenology').open && route.params.get('study')==='south') {
          at('phenology-body').querySelector('[data-p="transfer"]')?.scrollIntoView({block:'start'});
        }
      });
    }
  });
  let upload = null;
  let uploaded = [];
  let zone;
  let currentRequest = {};
  let verificationPair = study.default_pair_id;
  let selectionToken = 0;
  let mapToken = 0;
  let comparisonToken = 0;
  const design = study.zones.map(item => [item.id, item.name]);
  const plots = (units.units || []).filter(item => item.geometry).map(item =>
    ['unit:' + (item.id || item.unit_id), '监测边界 · ' + item.name]);
  const sourceNames = Object.fromEntries((units.sources || []).map(item => [item.id, item.title]));
  at('zone').innerHTML = options([...design, ...plots]);
  const ledger = view.querySelector('details.campaign');
  if (ledger && route.params.get('ledger')==='1') ledger.open = true;
  const requested = route.params.get('unit_id') ? 'unit:' + route.params.get('unit_id') : route.params.get('zone_id');
  const initialZone = [...design,...plots].some(([id]) => id === requested) ? requested : null;
  at('zone').value = initialZone || design.find(row => row[0] === 'south-w500-e3000')?.[0] || design[0][0];
  zonePicker(at('zone'));
  let initialPair = route.params.get('pair_id');
  let layer = ['before','after'].includes(route.params.get('layer')) ? route.params.get('layer') : 'change';

  function saveSelection(pair) {
    if (currentRequest.geojson) return;
    const scope = currentRequest.unit_id ? {unit_id:currentRequest.unit_id} : {zone_id:currentRequest.zone_id};
    route.saveRoute({...scope, pair_id:pair ?? '', layer, ...(ledger?.open ? {ledger:'1'} : {}),
      ...(route.params.get('study')==='south' && scope.zone_id==='south-w500-e3000' ? {study:'south'} : {})});
  }

  async function renderMap(pair, layer) {
    const token = ++mapToken;
    const parameters = {...currentRequest, pair_id:pair.id};
    at('map-status').textContent = '正在绘制盖度图…';
    try {
      const data = parameters.geojson ? await api(endpoint + 'map', parameters) :
        await api(endpoint + 'map?' + query(parameters));
      if (isCurrent() && token === mapToken) {
        const canvas=at('map');
        canvas.paint=()=>drawMap(canvas,data,layer);
        canvas.paint();
        at('map-status').textContent = data.width ? '' : '请扩大范围，至少覆盖一个影像像元的中心。';
      }
    } catch (error) {
      if (isCurrent() && token === mapToken) at('map-status').textContent = error.message;
    }
  }

  async function render(requestedPair) {
    const scopeToken = selectionToken;
    const pairToken = ++comparisonToken;
    at('verify-window').textContent = '';
    const saved = zone.validation;
    at('validation').innerHTML = saved ? '<p>最近归档 ' + esc(saved.created.slice(0, 10)) +
      ' · ' + saved.matched_samples + ' 个配对 · 过境日期 ' + esc(saved.matched_dates.join('、')) +
      ' <button data-r="history" type="button">打开核验记录</button></p>' : '';
    if (saved) at('history').onclick = async () => {
      try {
        const data = currentRequest.geojson ? await api(endpoint + 'validation', currentRequest) :
          await api(endpoint + 'validation?' + query(currentRequest));
        if (isCurrent() && scopeToken === selectionToken && data.runs[0]) at('validation').innerHTML = validationView(data.runs[0], study.methods);
      } catch (error) {
        if (isCurrent() && scopeToken === selectionToken) at('validation').textContent = error.message;
      }
    };
    at('verification').disabled = true;
    if(zone.local){
      at('result').innerHTML='<h3>'+esc(zone.name)+'</h3><div data-local></div>';
      mountSamples(at('result').querySelector('[data-local]'),zone.local,zone.id,requestedPair,p=>saveSelection(p.id));
      return;
    }
    if (!zone.comparisons.length) {
      at('result').innerHTML = '<h3>' + esc(zone.name) + '</h3><p>' + esc(zone.status === '仅定位' ? '仅定位 · 查看工程边界与设计面积' : zone.status) + '</p>';
      if (zone.status==='仅定位'){
        const link=document.createElement('a');
        link.href='#xilutian?zone_id='+encodeURIComponent(zone.id);
        link.textContent='打开分区评估 ↗';
        at('result').append(link);
      }
      saveSelection('');
      return;
    }
    const scopeNote = '<h3>' + esc(zone.name) + '</h3><p class="remote-note">' +
      esc(zone.scope_type==='设计参考核心' ? '分区分析范围' : zone.scope_type) + (sourceNames[zone.source_id] ? ' · 边界来源 ' + esc(sourceNames[zone.source_id]) : '') +
      ' · 边界面积 ' + area(zone.projected_geometry_ha) + ' · 影像统计面积 ' +
      area(zone.scope_ha) + (zone.outside_archive_geometry_ha > 0 ? ' · 影像范围外 ' + area(zone.outside_archive_geometry_ha) : '') +
      '</p>';
    at('dates').innerHTML = '<label>时间对照<select data-r="pair">' +
      options([['','请选择时间对照'],...zone.comparisons.map(item => [item.id, item.label.replaceAll('固定足迹','共同观测区').replace('盛夏全过境 · 逐像元中位数','盛夏多景合成 · 盖度中位数')])]) +
      '</select></label><label>自选基期<select data-r="before">' +
      options(study.scenes.map(item => [item.date, item.date])) + '</select></label>' +
      '<label>自选评估期<select data-r="after">' + options(study.scenes.map(item => [item.date, item.date])) +
      '</select></label><button data-r="custom" type="button">对比两景</button>';
    at('result').innerHTML = '<div data-r="pair-result"></div>' + scopeNote +
      annualPanel(study.coverage?.zones?.[currentRequest.zone_id]) +
      detail('逐景覆盖分布', sceneDetails(zone, study.methods)) +
      detail('影像质量与缺测面积', qualityDetails(zone)) +
      detail('历年同一范围的季节变化', phenologyDetails(zone)) +
      detail('坡度、坡向、坡位与地类背景', layersDetails(zone)) +
      detail('增绿和减绿区域的持续时间', remaining(zone)) +
      detail('年度地类筛查（Landsat）', landsatDetails(zone));
    const drawPair = pair => {
      saveSelection(pair.id);
      if (!pair.id.startsWith('summer_census')) {
        at('before').value = pair.before_dates[0];
        at('after').value = pair.after_dates.at(-1);
      }
      const preset = zone.comparisons.some(item => item.id === pair.id);
      at('pair').options[0].textContent = preset ? '请选择时间对照' : '自选时段';
      at('pair').value = preset ? pair.id : '';
      const singlePair = pair.before_dates.length === 1 && pair.after_dates.length === 1;
      at('verification').disabled = !zone.scope_ha;
      at('plan').disabled = at('verify').disabled = !singlePair;
      verificationPair = pair.id;
      at('verify-window').textContent = singlePair
        ? '抽样范围取 ' + pair.before_dates[0] + ' 和 ' + pair.after_dates[0] +
          ' 的共同观测区。实测日期与卫星过境日期最多相差 3 天。'
        : '请在基期和评估期各选一景影像，开展抽样和盖度核验。';
      const x = pair.methods.snap;
      const last = pair.after_summary || zone.observations.find(s => s.date === pair.after_dates.at(-1))?.methods.snap;
      const dateNote = '<p class="remote-note">基期 ' + esc(pair.before_dates.join('、')) +
        ' · 评估期 ' + esc(pair.after_dates.join('、')) + ' · 盖度变化以百分点（pp）计</p>';
      const metrics = '<div class="remote-metrics" aria-label="盖度统计 · 10 m">' +
        metric('共同有效面积', x.common_ha) + metric('缺测面积', x.missing_ha) +
        metric('平均变化', x.delta.mean, 'pp') + metric('增加 ≥ 10 pp', x.gain_ha) +
        metric('损失 ≤ −10 pp', x.loss_ha) + metric('稳定面积', x.stable_ha) +
        '</div>';
      at('pair-result').innerHTML = metrics +
        '<div class="remote-grid"><section><div class="remote-map-head"><h3>覆盖变化图 · 10 m</h3><label>图层<select data-r="layer">' +
        options([['change','增减与缺测'],['before','前期覆盖度'],['after','后期覆盖度']]) +
        '</select></label></div><canvas data-r="map" width="640" height="335" aria-label="选定范围的 SNAP FCOVER 增损和缺测栅格"></canvas>' +
        '<p class="remote-note" data-r="map-status" role="status"></p>' +
        '<div class="remote-legend" data-r="legend"></div></section><section><h3>覆盖度分布<span class="panel-count">' +
        esc(pair.after_summary ? '评估期多景合成' : pair.after_dates.at(-1)) + ' · ha</span></h3>' +
        histogram(last, study.thresholds.histogram_cutpoints_pct) +
        '<dl class="remote-breakdown">' +
        '<div><dt>评估期低覆盖</dt><dd>' + area(last?.low_cover_ha) + '</dd></div>' +
        '<div><dt>评估期缺测</dt><dd>' + area(last?.missing_ha) + '</dd></div>' +
        '<div><dt>同一区域低盖度面积</dt><dd>' + area(x.before_low_cover_ha) + ' → ' + area(x.after_low_cover_ha) + '</dd></div>' +
        '</dl><h3>绿色投影面积<span class="panel-count">共同范围 · 估算值</span></h3>' +
        '<dl class="remote-breakdown">' +
        '<div><dt>增加</dt><dd class="gain">' + area(x.gain_cover_ha) + '</dd></div>' +
        '<div><dt>损失</dt><dd class="loss">' + area(x.loss_cover_ha) + '</dd></div>' +
        '<div><dt>净变化</dt><dd>' + (x.net_cover_ha > 0 ? '+' : '') + area(x.net_cover_ha) + '</dd></div>' +
        '</dl></section></div>' + dateNote +
        detail('覆盖模型与两期分布', compareDetails(pair, study.methods)) +
        detail('同一范围内的估测差异与地形校正', differenceDetails(pair, study.methods));
      const canvas=at('map');
      gridSwitch(canvas.previousElementSibling,()=>canvas.paint?.());
      const showLayer = () => {
        layer = at('layer').value;
        saveSelection(pair.id);
        const legend = layer === 'change' ?
          ['缺测', '增加', '损失', '稳定'].map((name, i) => [name, 'rgb(' + mapColors[i].slice(0, 3).join(',') + ')']) :
          [['缺测','#74808a'],['0%','#ae7e4d'],['100%','#36c96c']];
        at('legend').innerHTML = legend.map(([name, color]) => '<span><i style="background:' + color +
          '"></i>' + name + '</span>').join('');
        renderMap(pair, layer);
      };
      at('layer').value = layer;
      at('layer').onchange = showLayer;
      showLayer();
    };
    at('before').value = zone.comparisons[0].before_dates[0];
    at('after').value = zone.comparisons[0].after_dates[0];
    function clearPair(message) {
      ++mapToken;
      at('verification').disabled = true;
      at('verify-window').textContent = '';
      at('pair-result').textContent = message;
    }
    async function compute(pair_id, expected) {
      const current = () => isCurrent() && scopeToken === selectionToken && expected === comparisonToken;
      at('notice').textContent = '';
      clearPair('正在计算两期共同观测面积…');
      try {
        const parameters = {...currentRequest, pair_id};
        const pair = parameters.geojson ? await api(endpoint + 'comparison', parameters) :
          await api(endpoint + 'comparison?' + query(parameters));
        if (current()) drawPair(pair);
      } catch (error) {
        if (!current()) return;
        saveSelection('');
        clearPair(error.message);
      }
    }
    at('custom').onclick = () => {
      at('pair').value = '';
      return compute('custom:' + at('before').value + ':' + at('after').value, ++comparisonToken);
    };
    at('pair').onchange = () => {
      ++comparisonToken;
      const pair = zone.comparisons.find(item => item.id === at('pair').value);
      if (pair) drawPair(pair);
      else {
        at('pair').options[0].textContent = '请选择时间对照';
        saveSelection('');
        clearPair('请选择时间对照，或计算自选两景。');
      }
    };
    if (requestedPair?.startsWith('custom:')) await compute(requestedPair, pairToken);
    else if (requestedPair === null) drawPair(zone.comparisons[0]);
    else {
      const pair = zone.comparisons.find(item => item.id === requestedPair);
      if (pair) drawPair(pair);
      else {
        saveSelection('');
        clearPair('当前范围没有对应的覆盖对照，请选择时间对照或自选两景。');
      }
    }
  }

  async function select() {
    const token = ++selectionToken;
    ++mapToken;
    ++comparisonToken;
    at('verification').disabled = true;
    at('verify-window').textContent = '';
    at('validation').replaceChildren();
    at('dates').replaceChildren();
    at('result').textContent = '正在读取评估范围…';
    at('notice').textContent = '';
    const requestedPair = initialPair;
    initialPair = null;
    const id = at('zone').value;
    const prefix = id.split(':')[0];
    at('phenology-body').dispatchEvent(new CustomEvent('engineering-zone',{detail:id}));
    try {
      if (prefix === 'upload') {
        const featureIndex = Number(id.split(':')[1]);
        zone = uploaded[featureIndex];
        currentRequest = {geojson:upload, feature_index:featureIndex};
      } else if (prefix === 'unit') {
        currentRequest = {unit_id:id.slice(5)};
        const data = await api(endpoint + 'summary?' + query(currentRequest));
        if (!isCurrent() || token !== selectionToken) return;
        zone = data.zones[0];
      } else {
        currentRequest = {zone_id:id};
        zone = study.zones.find(item => item.id === id);
      }
      await render(requestedPair);
    } catch (error) {
      if (isCurrent() && token === selectionToken) at('result').textContent = error.message;
    }
  }

  at('zone').onchange = select;
  at('upload').onclick = async () => {
    try {
      const file = at('geometry').files[0];
      if (!file) throw Error('请选择 GeoJSON 边界文件。');
      const geojson = JSON.parse(await file.text());
      const data = await api(endpoint + 'analyze', {geojson});
      if (!isCurrent()) return;
      upload = geojson;
      uploaded = data.zones;
      at('zone').innerHTML = options([...design, ...plots, ...uploaded.map((item, i) => ['upload:' + i, '上传 · ' + item.name])]);
      at('zone').value = 'upload:0';
      zonePicker(at('zone'));
      await select();
    } catch (error) {
      if (isCurrent()) at('notice').textContent = error.message;
    }
  };
  const planSettings = () => ({...currentRequest, pair_id:verificationPair,
    per_stratum:Number(at('size').value), seed:Number(at('seed').value)});
  at('plan').onclick = async () => {
    const expected = comparisonToken;
    try {
      const data = await api(endpoint + 'sampling', planSettings());
      if (!isCurrent() || expected !== comparisonToken) return;
      if (!data.rows.length) throw Error('当前两期没有共同有效像元。');
      csvDownload(data.rows, '西露天矿-' + zone.id + '-' + data.pair_id.replaceAll(':', '-') + '-分层抽样.csv');
      at('validation').textContent = '抽中 ' + data.rows.length + ' 个像元。可抽样面积 ' +
        area(data.population_ha) + '，共同观测区外 ' + area(data.unobserved_ha) + '。';
    } catch (error) {
      if (isCurrent() && expected === comparisonToken) at('validation').textContent = error.message;
    }
  };
  at('verify').onclick = async () => {
    const expected = comparisonToken;
    try {
      const file = at('csv').files[0];
      if (!file) throw Error('请选择填写好的样本表（CSV）。');
      const parameters = {...planSettings(), use_sampling_plan:at('designed').checked};
      const samples_csv = await file.text();
      if (!isCurrent() || expected !== comparisonToken) return;
      const data = await api(endpoint + 'validate', {...parameters, samples_csv});
      if (isCurrent() && expected === comparisonToken) at('validation').innerHTML = validationView(data, study.methods);
    } catch (error) {
      if (isCurrent() && expected === comparisonToken) at('validation').textContent = error.message;
    }
  };
  await select();
  if (isCurrent() && route.params.get('study')==='south') at('phenology').open=true;
}
