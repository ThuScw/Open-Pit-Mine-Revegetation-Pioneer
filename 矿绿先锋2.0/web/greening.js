import {drawZones,drawGrids,gridSwitch} from './regions.js';
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));

const missing = '—';
const number = (value, decimals = 2) => Number.isFinite(value) ? value.toFixed(decimals) : missing;
const unit = (value, suffix, decimals = 2) => Number.isFinite(value) ? number(value, decimals) + suffix : missing;
const fraction = value => unit(Number.isFinite(value) ? value * 100 : null, '%', 1);
const signed = (value, suffix) => Number.isFinite(value) ? (value > 0 ? '+' : '') + unit(value, suffix) : missing;
const coordinate = (value, lat, decimals = 4) => Number.isFinite(value) ?
  Math.abs(value).toFixed(decimals) + '° ' + (lat ? (value < 0 ? 'S' : 'N') : (value < 0 ? 'W' : 'E')) : missing;
const q = (root, name) => root.querySelector(name);
const query = (path, params) => path + '?' + new URLSearchParams(params);
const time = value => value ? String(value).replace('T', ' ').replace(/(?:\.\d+)?\+08:00$/, '') : missing;
const utc = value => value ? String(value).replace('T', ' ').replace(/(?:\.\d+)?(?:Z|\+00:00)$/, ' UTC') : '采集时刻未归档';
const beijing = value => Number.isFinite(Date.parse(value)) ? new Date(Date.parse(value) + 288e5).toISOString().slice(0, 19) : null;
const sceneTime = scene => scene?.beijing_time || scene?.datetime_local || beijing(scene?.acquired_at || scene?.datetime) || scene?.date;
const sceneId = scene => scene.scene_id || scene.id;
const earlier = (a, b) => String(a.acquired_at || a.datetime || a.date || '').localeCompare(String(b.acquired_at || b.datetime || b.date || ''));
const labels = ['基期', '本期', '复查期'];
const choices = new Map();
const dataChoices = new Map();
const categoryColors = {
  gain: '#65c98c', loss: '#e4804f', retained: '#1d8279', redegraded: '#d34c65',
  persistent_exposure: '#c5a365', stable: '#526e78', uncertain: '#8f82b6',
  unknown: '#a7b5c6', observed: '#26846d',
};
const fvcColors = ['#b99662', '#d8cd81', '#a7c775', '#5bb466', '#197a56'];
const changeColors = ['#c6544f', '#ef9b6d', '#d0d3ca', '#7cbc90', '#197a56'];
const fvcLegend = ['0–20%', '20–40%', '40–60%', '60–80%', '80–100%'];
const changeLegend = ['≤−20', '−20 至 −5', '−5 至 +5', '+5 至 +20', '≥+20'];
const indexLayers = ['ndvi', 'savi', 'evi2', 'ndre', 'bsi'];
const mapLayers = [['categories', '分区'], ['fvc', '覆盖度'], ['delta', '覆盖变化'], ['source', '源影像'],
  ...indexLayers.map(name => [name, name.toUpperCase()])];
const vegetationBins = {bounds: [0, .2, .4, .6], colors: fvcColors,
  labels: ['<0', '0 至 0.2', '0.2 至 0.4', '0.4 至 0.6', '≥0.6']};
const bareSoilBins = {bounds: [-.3, -.1, .1, .3], colors: ['#197a56', '#83b877', '#d5ca84', '#c58850', '#975332'],
  labels: ['<−0.3', '−0.3 至 −0.1', '−0.1 至 0.1', '0.1 至 0.3', '≥0.3']};
const indexBins = layer => layer === 'bsi' ? bareSoilBins : vegetationBins;
const metricNames = [
  ['planned_ha', '监测范围', ' ha'],
  ['common_valid_ha', '共同有效面积', ' ha'],
  ['missing_ha', '缺测面积', ' ha'],
  ['fvc_before_pct', '基期平均盖度', '%'],
  ['fvc_after_pct', '末期平均盖度', '%'],
  ['delta_fvc_pp', '平均覆盖度变化', ' 个百分点', true],
  ['gain_ha', '新增复绿面积', ' ha'],
  ['loss_ha', '盖度下降面积', ' ha'],
  ['net_gain_ha', '复绿净变化面积', ' ha', true],
  ['retained_ha', '保持复绿面积', ' ha'],
  ['retention_rate_pct', '复绿保持率', '%'],
  ['persistent_exposure_ha', '持续低覆盖面积', ' ha'],
  ['redegraded_ha', '再次低覆盖面积', ' ha'],
];

function button(text, action, classes = '') {
  return '<button type="button" class="' + classes + '" data-green="' + action + '">' + text + '</button>';
}

function table(headers, rows, empty = '暂无记录') {
  return '<div class="table-wrap green-table"><table><thead><tr>' +
    headers.map(label => '<th scope="col">' + escapeHtml(label) + '</th>').join('') +
    '</tr></thead><tbody>' + (rows.length ? rows.map(row => '<tr>' +
      row.map(cell => '<td>' + cell + '</td>').join('') + '</tr>').join('') :
    '<tr><td colspan="' + headers.length + '">' + escapeHtml(empty) + '</td></tr>') +
    '</tbody></table></div>';
}

function panel(title, id, content, action = '') {
  return '<section class="panel green-panel"><div class="panel-head"><h2>' +
    title + '</h2>' + action + '</div><div class="panel-body" id="' + id + '">' +
    content + '</div></section>';
}

function notice(message, error = false) {
  return '<p class="green-note' + (error ? ' green-error' : '') + '"' + (error ? ' role="alert"' : '') +
    '>' + escapeHtml(message) + '</p>';
}

function satelliteName(name) {
  return String(name || missing)
    .replace(/^sentinel-2$/i, 'Sentinel-2')
    .replace(/^hls$/i, 'HLS')
    .replace(/^(?:s2|sentinel-?2)([abc])$/i, (_, id) => 'Sentinel-2' + id.toUpperCase())
    .replace(/^landsat[-_ ]?(8|9)$/i, 'Landsat $1');
}

function metricList(metrics, count) {
  return '<dl class="green-metrics">' + metricNames.filter(([key]) => Object.hasOwn(metrics, key) && Number.isFinite(metrics[key]) &&
    (count > 1 || !['fvc_before_pct', 'delta_fvc_pp', 'gain_ha', 'loss_ha', 'net_gain_ha',
      'retained_ha', 'retention_rate_pct', 'persistent_exposure_ha', 'redegraded_ha'].includes(key)))
    .map(([key, label, suffix, sign]) => '<div><dt>' + (count === 1 && key === 'fvc_after_pct' ? '平均盖度' : label) + '</dt><dd>' +
      (sign ? signed(metrics[key], suffix) : unit(metrics[key], suffix)) + '</dd></div>').join('') + '</dl>';
}

function legend(colors, names) {
  return '<div class="green-legend">' + names.map((name, i) => '<span><i style="--swatch:' +
    colors[i] + '"></i>' + escapeHtml(name) + '</span>').join('') + '</div>';
}

function mapLegend(map, layer) {
  if (layer === 'fvc') return legend([...fvcColors, categoryColors.unknown], [...fvcLegend, '缺测']);
  if (layer === 'delta') return legend([...changeColors, categoryColors.unknown], [...changeLegend.map(v => v + ' pp'), '缺测']);
  if (indexLayers.includes(layer)) {
    const bins = indexBins(layer);
    return legend([...bins.colors, categoryColors.unknown], [...bins.labels, '缺测']);
  }
  const entries = Object.entries(map.legend || {}).filter(([code]) => categoryColors[code]);
  return legend(entries.map(([code]) => categoryColors[code]), entries.map(([, name]) => name));
}

function drawMap(canvas, map, geometry, layer, sceneIndex = 0, overlays=false) {
  const ctx = canvas.getContext('2d');
  const [west, south, east, north] = map.bounds;
  const midpoint = (south + north) / 2;
  const lonScale = Math.max(0.01, Math.cos(midpoint * Math.PI / 180));
  const w = canvas.width, h = canvas.height;
  // Leave room for complete latitude labels and a separate line for the scale bar.
  ctx.font = '14px system-ui,sans-serif';
  const latitudeWidth = Math.max(...[north, south].map(lat => ctx.measureText(coordinate(lat, true)).width));
  const side = Math.max(58, Math.ceil(latitudeWidth) + 14);
  const scale = Math.min((w - 2 * side) / Math.max((east - west) * lonScale, 1e-8),
    (h - 114) / Math.max(north - south, 1e-8));
  const project = ([lon, lat]) => [w / 2 + (lon - (west + east) / 2) * lonScale * scale,
    h / 2 - (lat - midpoint) * scale];
  const [left, top] = project([west, north]);
  const [right, bottom] = project([east, south]);
  const corners = map.corners?.map(row => row.map(project));
  const at = (y, x) => corners?.[y]?.[x] || [left + (right - left) * x / map.width,
    top + (bottom - top) * y / map.height];
  const cell = (x, y) => [at(y, x), at(y, x + 1), at(y + 1, x + 1), at(y + 1, x)];
  const path = points => {
    ctx.beginPath();
    points.forEach(([x, y], i) => i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y));
    ctx.closePath();
  };
  ctx.fillStyle = '#102438';
  ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = '#152e43';
  ctx.fillRect(left, top, right - left, bottom - top);
  ctx.lineCap = 'round';
  const isIndex = indexLayers.includes(layer);
  const matrix = isIndex ? map.layers?.[layer]?.[sceneIndex] ?? map.values : layer === 'fvc' ?
    map.layers.fvc[sceneIndex] : layer === 'delta' ? map.layers.delta_fvc_pp : map.categories;
  const colorFor = value => {
    if (value == null) return categoryColors.unknown;
    if (layer === 'fvc') return fvcColors[Math.min(4, Math.max(0, Math.floor(value / 20)))];
    if (layer === 'delta') return changeColors[value <= -20 ? 0 : value < -5 ? 1 : value <= 5 ? 2 : value < 20 ? 3 : 4];
    if (isIndex) {
      const bins = indexBins(layer);
      const bin = bins.bounds.findIndex(bound => value < bound);
      return bins.colors[bin < 0 ? bins.colors.length - 1 : bin];
    }
    return categoryColors[value] || categoryColors.unknown;
  };
  const shape = map.geometry || geometry;
  const rings = shape?.type === 'Polygon' ? shape.coordinates :
    shape?.type === 'MultiPolygon' ? shape.coordinates.flat() : [];
  const boundary = new Path2D();
  for (const ring of rings) {
    ring.map(project).forEach(([x, y], i) => i ? boundary.lineTo(x, y) : boundary.moveTo(x, y));
    boundary.closePath();
  }
  ctx.save();
  if (rings.length) ctx.clip(boundary, 'evenodd');
  matrix?.forEach((row, y) => row.forEach((value, x) => {
    if (map.categories && map.categories[y]?.[x] == null) return;
    path(cell(x, y));
    ctx.fillStyle = colorFor(value);
    ctx.fill();
    ctx.strokeStyle = ctx.fillStyle;
    ctx.lineWidth = 0.6;
    ctx.stroke();
  }));
  ctx.restore();
  if(overlays){
    ctx.save();
    const windowRect=new Path2D();
    windowRect.rect(left,top,right-left,bottom-top);
    ctx.clip(windowRect);
    drawZones(ctx,project,'',1,false);
    drawGrids(ctx,project,1.15);
    ctx.restore();
  }
  ctx.strokeStyle = '#e8f4f3';
  ctx.lineWidth = 1.35;
  ctx.setLineDash([4, 2.5]);
  ctx.stroke(boundary);
  ctx.setLineDash([]);
  ctx.strokeStyle = '#7894aa';
  ctx.lineWidth = 1;
  ctx.strokeRect(left, top, right - left, bottom - top);
  ctx.fillStyle = '#dcecf3';
  const longitudeGap = Math.max(...[west,east].map(lon => ctx.measureText(coordinate(lon, false)).width)) + 10;
  const offset = Math.max(0, (longitudeGap - (right - left)) / 2);
  ctx.textAlign = 'center';
  ctx.fillText(coordinate(west, false), left - offset, bottom + 21);
  ctx.fillText(coordinate(east, false), right + offset, bottom + 21);
  ctx.textAlign = 'right';
  ctx.fillText(coordinate(north, true), left - 7, top + 5);
  ctx.fillText(coordinate(south, true), left - 7, bottom);
  ctx.textAlign = 'center';
  ctx.font = 'bold 17px system-ui,sans-serif';
  ctx.fillText('↑ N', w - 28, 29);
  const metersPerPixel = 111195 / scale;
  const practical = 87 * metersPerPixel;
  const exponent = 10 ** Math.floor(Math.log10(practical));
  const barMeters = [5, 2, 1].map(n => n * exponent).find(n => n <= practical);
  const barWidth = barMeters / metersPerPixel;
  ctx.fillStyle = '#dcecf3';
  ctx.fillRect(w - 17 - barWidth, h - 17, barWidth, 3);
  ctx.font = '12px system-ui,sans-serif';
  ctx.fillText(barMeters + ' m', w - 17 - barWidth / 2, h - 23);

  return event => {
    const rect = canvas.getBoundingClientRect();
    const pointX = (event.clientX - rect.left) / rect.width * w;
    const pointY = (event.clientY - rect.top) / rect.height * h;
    if (rings.length && !ctx.isPointInPath(boundary, pointX, pointY, 'evenodd')) return '请选择地块轮廓内的像元。';
    const px = Math.floor((pointX - left) / (right - left) * map.width);
    const py = Math.floor((pointY - top) / (bottom - top) * map.height);
    for (let y = Math.max(0, py - 3); y <= Math.min(map.height - 1, py + 3); y++) {
      for (let x = Math.max(0, px - 3); x <= Math.min(map.width - 1, px + 3); x++) {
        if (map.categories && map.categories[y]?.[x] == null) continue;
        path(cell(x, y));
        if (!ctx.isPointInPath(pointX, pointY)) continue;
        const lat = midpoint - (pointY - h / 2) / scale;
        const lon = (west + east) / 2 + (pointX - w / 2) / (scale * lonScale);
        const classification = map.legend?.[map.categories?.[y]?.[x]] || '地块内像元';
        const value = layer === 'fvc' ? unit(matrix?.[y]?.[x], '%', 1) :
          layer === 'delta' ? signed(matrix?.[y]?.[x], ' 个百分点') : isIndex ? number(matrix?.[y]?.[x], 4) : classification;
        return coordinate(lon, false, 5) + ' · ' + coordinate(lat, true, 5) + ' · ' + (value === missing ? '缺测' : value);
      }
    }
    return '请选择地块轮廓内的像元。';
  };
}

function sceneOptions(scenes, current) {
  return '<option value="">请选择影像</option>' + scenes.map(scene => '<option value="' +
    escapeHtml(sceneId(scene)) + '"' + (sceneId(scene) === current ? ' selected' : '') + '>' +
    escapeHtml(time(sceneTime(scene)) + ' · ' + satelliteName(scene.platform || sceneId(scene)) + (scene.tile ? ' / ' + scene.tile : '')) + '</option>').join('');
}

function defaultSelection(scenes, observations) {
  const usable = observations.filter(row => Number.isFinite(row.ndvi) && (row.valid_fraction ?? 1) >= 0.5);
  const valid = scenes.filter(scene => usable.some(row => sceneId(row) === sceneId(scene)));
  const summer = valid.filter(scene => /-(06|07|08)-/.test(sceneTime(scene) || ''));
  const recent = summer.at(-1);
  const similar = recent && summer.filter(scene => {
    const t = sceneTime(scene), latest = sceneTime(recent);
    return t.slice(0, 4) !== latest.slice(0, 4) &&
      Math.abs(Date.parse('2000' + t.slice(4, 10)) - Date.parse('2000' + latest.slice(4, 10))) <= 25 * 86400000;
  });
  const preferred = similar?.length ? [similar.at(-1), recent] : (valid.length ? valid : scenes).slice(-1);
  return preferred.map(sceneId);
}

function calibrationText(calibration) {
  if (!calibration) return '';
  if (calibration.label) return calibration.label;
  const mode = calibration.mode === 'calibrated' ? '样方校准' : '默认参照值';
  return mode + ' · 裸土 NDVI ' + number(calibration.ndvi_soil, 3) +
    ' · 全覆盖 NDVI ' + number(calibration.ndvi_vegetation, 3) +
    (calibration.mode === "calibrated" && calibration.version ? ' · 校准批次 ' + calibration.version : '') +
    (calibration.mode === "calibrated" && calibration.source ? ' · 依据 ' + calibration.source : '');
}

export function greeningView(selectPlot) {
  return '<div class="green-workbench"><div class="page-heading"><div><h1>绿化评估</h1>' +
    '</div><div class="heading-actions">' +
    button('下载评价报告', 'report') + '</div></div><div class="green-layout">' +
    '<div class="green-primary">' +
    panel('空间对比', 'green-map-panel', notice('正在读取逐景影像…'), '<span id="green-spatial-meta" class="muted"></span>') +
    '<div id="green-analysis"></div></div><aside class="green-controls">' +
    panel('地块与对比影像', 'green-control-panel',
      '<label class="green-field">历史网格或登记地块' + selectPlot + '</label><div id="green-scene-controls"></div>' +
      '<details id="green-calibration"><summary>覆盖度校准和阈值</summary><div id="green-calibration-controls"></div></details>' +
      '<div class="green-actions">' + button('计算盖度与面积', 'compare', 'primary') +
      '<button type="button" data-page="inspection">查看斑块复核</button></div><div id="green-control-status" role="status"></div>') +
    panel('面积与覆盖度', 'green-metric-panel', notice('请选择影像查看盖度和面积。')) +
    '</aside></div>' +
    panel('观测时间轴', 'green-observation-panel', notice('正在读取原始采集记录…'),
      '<div class="green-window-controls"><label class="green-inline-field" id="green-bin-control" hidden>北京时间日期 ' +
      '<input type="date" id="green-bin-day"></label>' +
      '<label class="green-inline-field">时间窗 <select id="green-hours" aria-label="北京时间时间窗">' +
      '<option value="raw">逐景观测</option><option value="1">1 小时</option><option value="3">3 小时</option>' +
      '<option value="6">6 小时</option></select></label></div>') +
    panel('下一生长季展望', 'green-outlook-panel', notice('正在读取展望与回测…')) + '</div>';
}

function renderRecommendations(result) {
  const m = result.metrics || {};
  const supplied = result.recommendations || [];
  if (Array.isArray(supplied) && supplied.length && supplied.every(item => typeof item === 'string')) return supplied;
  const items = [];
  if (m.redegraded_ha > 0) items.push('在再次低覆盖位置核对影像和现场照片，记录裸地、遮阴或植被稀疏的实际范围。');
  if (m.persistent_exposure_ha > 0) items.push('在持续低覆盖区核对底材、坡向、观测排除范围及样方盖度。');
  if (m.loss_ha > 0) items.push('在相近物候条件下补采覆盖损失区，现场核查时对照基期和本期影像。');
  if (m.gain_ha > 0) items.push('在下一可比生长季复查新增复绿区，记录能持续保持的位置。');
  if (m.missing_ha > 0) items.push('为缺测区补选低云影像，复评时沿用同一监测边界。');
  if (m.common_valid_ha > 0 && !items.length) items.push('在下一生长季的相同阶段复测盖度。');
  return items;
}

function listNotes(items) {
  return items.length ? '<ul class="green-notes">' + items.map(text => '<li>' + escapeHtml(text) + '</li>').join('') + '</ul>' : '';
}

function zoneTable(result) {
  const patches = result.patches?.features;
  if (!patches?.length) return '';
  const dates = result.observations.map(scene => sceneTime(scene).slice(0, 10)).join(' / ');
  return table(['分区', '面积（ha）', '经度 / 纬度（WGS84）', '影像日期'], patches.map(feature => {
    const patch = feature.properties;
    const position = feature.geometry?.coordinates?.[0]?.[0];
    const coord = Array.isArray(position) ? position.map((x, i) => coordinate(x, i > 0, 5)).join(' / ') : missing;
    return [escapeHtml(result.map.legend?.[patch.category] || patch.category), number(patch.area_ha),
      escapeHtml(coord), escapeHtml(dates)];
  }));
}

function sceneMetrics(observations) {
  const hasTarget = observations.some(scene => Number.isFinite(scene.metrics?.target_area_ha));
  const headers = ['北京时间', '有效面积（ha）', '平均盖度', '绿色覆盖折算（ha）'];
  if (hasTarget) headers.push('达到目标的面积（ha）', '达到目标的面积占比');
  return table(headers, observations.map(scene => {
    const m = scene.metrics || {};
    const values = [escapeHtml(time(sceneTime(scene))), number(m.valid_ha), unit(m.mean_fvc_pct, '%'),
      number(m.green_equivalent_ha)];
    if (hasTarget) values.push(number(m.target_area_ha), unit(m.target_pct, '%'));
    return values;
  }));
}

function provenanceTable(observations) {
  return table(['卫星平台', '影像分辨率', '采集时间（北京）', '有效像元占比'], observations.map(scene => {
    const meta = scene.provenance || scene;
    return [escapeHtml(satelliteName(meta.platform || scene.platform)),
      unit(meta.resolution_m, ' m', 0), escapeHtml(time(sceneTime(scene))),
      fraction(scene.quality?.valid_fraction)];
  }));
}

function sceneCaption(scene, index, count) {
  return (count > 1 ? labels[index] + ' · ' : '') + time(sceneTime(scene));
}

function sourceFigures(result) {
  const observations = result.observations;
  return observations.map((scene, index) => {
    const preview = result.quicklooks?.[index];
    const title = sceneCaption(scene, index, observations.length);
    const available = /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(preview?.data_url || '');
    const message = preview?.status === 'no_valid_pixels' ? '质量筛选后未找到可显示的像元。' :
      preview?.label || '该场景暂无可用的源影像预览。';
    const [west, south, east, north] = preview?.bounds || [];
    return '<figure class="green-source-image"><figcaption>' + escapeHtml(title) + '</figcaption>' +
      (available ? '<img src="' + preview.data_url + '" width="' + escapeHtml(preview.width) + '" height="' +
        escapeHtml(preview.height) + '" alt="' + escapeHtml(title + ' · ' + preview.label) + '">' : '') +
      '<div class="green-source-info">' + (available ? notice(preview.label + ' · 分辨率 ' + unit(preview.resolution_m, ' m', 0) +
        ' · 有效范围 ' + fraction(preview.valid_fraction)) : notice(message)) +
      (Number.isFinite(west) ? notice(coordinate(west, false) + ' – ' + coordinate(east, false) + ' · ' +
        coordinate(south, true) + ' – ' + coordinate(north, true) + ' · WGS84 · 北向上') : '') +
      (available && preview.valid_fraction < 1 ? notice('透明处为云影遮挡或缺测区域。') : '') + '</div></figure>';
  }).join('');
}

function indexSceneMap(map, layer, index) {
  if (layer === 'ndre' || layer === 'bsi') return map.observation_maps?.[index]?.[layer];
  return map.layers?.[layer]?.[index] ? map : null;
}

function renderMaps(root, result, plot, prefs) {
  const maps = q(root, '#green-map-panel');
  const map = result.map;
  const observations = result.observations;
  const layers = mapLayers.filter(([name]) => ['fvc', 'source'].includes(name) ||
    (indexLayers.includes(name) ? observations.some((_, i) => indexSceneMap(map, name, i)) : observations.length > 1));
  const layer = layers.some(([name]) => name === prefs.layer) ? prefs.layer : 'fvc';
  const tabs = '<div class="green-map-tabs" aria-label="地图图层">' + layers.map(([name, label]) =>
    '<button type="button" aria-pressed="' + String(name === layer) + '" data-layer="' + name + '">' + label + '</button>'
  ).join('') + '</div>';
  q(root, '#green-spatial-meta').textContent = plot.name + ' · ' + observations.length + ' 景影像';
  if (layer === 'source') {
    maps.innerHTML = tabs + '<div class="green-maps" style="--maps:' + observations.length + '">' + sourceFigures(result) + '</div>';
    return;
  }
  const isIndex = indexLayers.includes(layer);
  const available = isIndex ? observations.map((_, i) => indexSceneMap(map, layer, i)) : [];
  const requested = observations.findIndex(scene => sceneId(scene) === prefs.indexScene);
  const selected = available[requested] ? requested : available.findLastIndex(Boolean);
  const indexMap = available[selected];
  const indexOptions = isIndex ? '<label class="green-inline-field green-index-scene">影像日期 <select id="green-index-scene">' +
    observations.map((scene, i) => '<option value="' + escapeHtml(sceneId(scene)) + '"' +
      (selected === i ? ' selected' : '') + (available[i] ? '' : ' disabled') + '>' +
      escapeHtml(sceneCaption(scene, i, observations.length) + (available[i] ? '' : ' · 缺少波段')) + '</option>').join('') +
    '</select></label>' : '';
  const images = layer === 'fvc' ? observations.map((scene, i) => sceneCaption(scene, i, observations.length)) :
    [isIndex ? layer.toUpperCase() + ' · ' + sceneCaption(observations[selected], selected, observations.length) +
      ' · 网格 ' + unit(indexMap.resolution_m, ' m', 0) :
      layer === 'delta' ? '末期 − 基期 · 覆盖度变化（pp）' : '像元变化分区'];
  maps.innerHTML = tabs + indexOptions + '<div class="green-maps" style="--maps:' + images.length + '">' +
    images.map(name => '<figure><figcaption>' + escapeHtml(name) +
      '</figcaption><canvas width="700" height="415" role="img" aria-label="' + escapeHtml(name + ' · ' + plot.name) +
      '"></canvas></figure>').join('') + '</div>' +
    mapLegend(map, layer) + '<p class="green-map-readout" role="status">WGS84 · 点击地块内像元查看经纬度和值</p>';
  function paint(){
    maps.querySelectorAll('canvas').forEach((canvas,i)=>{
      const inspect = drawMap(canvas, indexMap || map, map.geometry || plot.geometry, layer, isIndex ? selected : i,true);
      canvas.onclick=event=>q(maps, '.green-map-readout').textContent=inspect(event);
    });
  }
  const control=gridSwitch(maps,paint);
  maps.prepend(control);
  paint();
}

function rowsMarkup(observations, prefix = []) {
  return observations.map(row => [...prefix, escapeHtml(time(row.beijing_time ?? row.datetime_local)),
    escapeHtml(satelliteName(row.platform)), number(row.ndvi, 3),
    number(row.savi, 3), number(row.evi2, 3), number(row.ndre, 3), number(row.bsi, 3),
    row.fvc_pct != null ? unit(row.fvc_pct, '%', 1) : fraction(row.fvc),
    fraction(row.valid_fraction)]);
}

function periodMarkup(data, headings) {
  const {monthly = [], growing_seasons = []} = data.summaries || {};
  if (!monthly.length && !growing_seasons.length) return '';
  const byScene = new Map((data.observations || []).map(row => [sceneId(row), row]));
  const seasonTable = table(['年度', '产品序列', '有效月份（5–9 月）', '范围', '等月权重 NDVI', '等月权重 估算盖度', 'FVC 有效月份'],
    [...growing_seasons].reverse().map(row => [row.year, escapeHtml(satelliteName(row.product_family)),
      escapeHtml(row.months_present.join('、') || missing), row.partial ? '部分月份' : '完整 5 个月', number(row.mean_ndvi, 3),
      fraction(row.mean_fvc), escapeHtml(row.fvc_months_present?.join('、') || missing)]));
  const monthList = [...monthly].reverse().map(row => '<details class="green-month"><summary>' +
    escapeHtml(row.month + ' · ' + satelliteName(row.product_family) + ' · ' + row.total_scenes + ' 景 / ' + row.observed_days +
      ' 个有效观测日 · 平均 NDVI ' + number(row.mean_ndvi, 3) + ' · 估算平均盖度 ' + fraction(row.mean_fvc)) + '</summary>' +
    table(headings, rowsMarkup(row.scene_ids.map(id => byScene.get(id)).filter(Boolean))) + '</details>').join('');
  return '<details><summary>查看生长季与月度汇总</summary>' +
    notice('月均值取每日观测中位数的平均值，生长季取有效月份的平均值。') +
    seasonTable + '<div class="green-summary-months">' + monthList + '</div></details>';
}

function timestamps(root, data, prefs, asOf) {
  const rows = data.observations || [];
  const headings = ['北京时间', '卫星', 'NDVI', 'SAVI', 'EVI2', 'NDRE', 'BSI', '估算盖度', '有效比例'];
  const output = q(root, '#green-observation-panel');
  let content = notice(rows.length + ' 条逐景观测' + (data.missing_time_count ?
    ' · 采集时刻缺失 ' + data.missing_time_count + ' 条' : ''));
  if (prefs.hours === 'raw') {
    const baseline = data.baseline_comparison;
    if (baseline) content += '<details><summary>查看历年同期覆盖度参照</summary>' + notice(baseline.reason) +
      (Number.isFinite(baseline.delta_fvc_pp) ? notice('本期估算盖度 ' + fraction(baseline.current_fvc) +
        ' · 参照 ' + fraction(baseline.reference_fvc) + ' · 偏差 ' + signed(baseline.delta_fvc_pp, ' 个百分点') +
        ' · 参照年份 ' + (baseline.years?.join('、') || missing)) : '') + '</details>';
    output.innerHTML = content + table(headings, rowsMarkup([...rows].reverse()), '当前日期范围暂无逐景观测') +
      periodMarkup(data, headings);
    return;
  }
  const day = prefs.day || asOf;
  const bins = (data.bins || []).filter(bin => String(bin.start).startsWith(day));
  const byScene = new Map(rows.map(row => [sceneId(row), row]));
  const hourly = bins.flatMap(bin => {
    const window = escapeHtml(time(bin.start).slice(11, 16) + '–' +
      (String(bin.end).startsWith(day) ? time(bin.end).slice(11, 16) : '24:00') + ' · ' + bin.count + ' 景');
    return bin.count ? rowsMarkup(bin.observations.map(id => byScene.get(typeof id === 'object' ? sceneId(id) : id))
      .filter(Boolean), [window]) : [[window, ...Array(headings.length).fill(missing)]];
  });
  const withoutTime = rows.filter(row => !row.acquired_at && !row.datetime);
  output.innerHTML = content + table(['北京时间窗', ...headings], hourly, '该日无过境观测') +
    (withoutTime.length ? '<details><summary>无完整过境时刻的记录</summary>' + table(headings, rowsMarkup(withoutTime)) +
      '</details>' : '');
}

function outlookMarkup(data) {
  const states = {exploratory: '峰值估计', insufficient: '可比年度不足', pending_origin: '尚未到起报日'};
  const intervals = value => Array.isArray(value) && value.length === 2 ?
    escapeHtml(value.join(' 至 ')) : missing;
  const forecast = (data.forecast || []).map(row => ['提前 ' + row.months + ' 个月',
    escapeHtml(row.origin), escapeHtml(row.target_date), escapeHtml(states[row.status] || row.status),
    number(row.estimate, 3), row.lower == null ? missing : number(row.lower, 3) + ' 至 ' + number(row.upper, 3),
    escapeHtml(row.training_years?.join('、') || missing)]);
  const backtests = (data.backtests || []).map(row => ['提前 ' + row.months + ' 个月', row.n,
    number(row.mae, 3), number(row.baseline_mae, 3), number(row.last_year_mae, 3) +
      (row.last_year_n ? '（' + row.last_year_n + ' 年）' : ''), fraction(row.coverage), number(row.width, 3),
    escapeHtml(row.years?.join('、') || missing)]);
  const phenology = [...(data.phenology || [])].reverse().map(row => [row.year, number(row.peak, 3),
    escapeHtml(row.peak_date || missing), intervals(row.sos), intervals(row.eos), intervals(row.season_length_range_days),
    escapeHtml(row.sos_reason || (row.sos ? '已观测到返青前后变化' : missing))]);
  const greenup = data.greenup_comparison;
  const greenupStates = {delayed: '返青偏晚信号', earlier: '早于历史区间', overlap: '与往年范围重叠',
    insufficient_current: '待补当期观测', insufficient_history: '待补往年记录'};
  const greenupMarkup = greenup ? '<h3>返青区间对比</h3>' + notice('同地块历史参照 · 至少 ' + greenup.minimum_reference_years + ' 年') +
    table(['评价年度', '当期观测区间', '历史范围（月日）', '参与年份', '相对偏移（天）', '判读状态', '下次复评窗口'], [[
      escapeHtml(greenup.year), intervals(greenup.current_sos), intervals(greenup.reference_sos_md),
      escapeHtml(greenup.reference_years?.join('、') || missing), intervals(greenup.delay_days),
      escapeHtml(greenupStates[greenup.status]), intervals(greenup.review_window)
    ]]) + notice(greenup.reason) : '';
  const peer = data.peer_comparison;
  const comparison = peer ? '<h3>同类地块对照</h3>' + notice(peer.reason) + (peer.status === 'matched' ?
    notice('过境 ' + peer.scene_id + ' · 参照中位 NDVI ' + number(peer.reference_ndvi, 3) +
      ' · 当前地块偏差 ' + signed(peer.delta_ndvi, '')) + table(['参照地块', '同一过境 NDVI'],
        peer.peers.map(plot => [escapeHtml(plot.plot_id + ' · ' + plot.name), number(plot.ndvi, 3)])) : '') : '';
  return notice((data.series_family || '卫星') + ' · 下一生长季 6 至 8 月 NDVI 峰值预测') +
    table(['提前时间', '起报日期', '目标日期', '状态', '峰值 NDVI', '历史范围', '依据年份'], forecast) +
    '<h3>逐年回测</h3>' + table(['提前时间', '检验年数', '平均绝对误差', '历史中位数误差',
      '去年同期误差', '范围覆盖率', '平均范围宽度', '回测年度'], backtests) +
    greenupMarkup + '<details><summary>查看历年返青与衰退时间</summary>' + notice(data.phenology_rule || '') +
    table(['年度', '峰值 NDVI', '峰值观测日', '返青区间', '衰退区间', '生长季长度（天）', '返青观测'], phenology) +
    '</details>' + comparison + listNotes(data.recommendations || []);
}

export function greeningSummary(result) {
  const m = result.metrics || {};
  const scenes = result.observations || [];
  if (scenes.length === 1) {
    const single = scenes[0].metrics || {};
    return Number.isFinite(single.mean_fvc_pct) ?
      '本次有效观测 ' + number(single.valid_ha) + ' 公顷，平均植被盖度为 ' + number(single.mean_fvc_pct) + '%。' :
      '该景影像在地块内缺测，请改选其他日期。';
  }
  if (!(m.common_valid_ha > 0) || !Number.isFinite(m.delta_fvc_pp))
    return '请改选有共同观测范围的影像。';
  const change = number(Math.abs(m.delta_fvc_pp)) === number(0) ? '与基期持平' :
    (m.delta_fvc_pp > 0 ? '比基期上升 ' : '比基期下降 ') + number(Math.abs(m.delta_fvc_pp)) + ' 个百分点';
  const retention = Number.isFinite(m.retained_ha) ? '复查时仍保持复绿的面积为 ' + number(m.retained_ha) + ' 公顷。' : '';
  return '共同观测 ' + number(m.common_valid_ha) + ' 公顷，末期平均植被盖度' + change + '。' + retention;
}

function saveReport(plot, asOf, result, outlook, data) {
  const map = result.map;
  const observations = result.observations;
  const images = observations.map((scene, i) => ['fvc', i, time(sceneTime(scene)) + ' · 植被盖度']);
  if (observations.length > 1) images.push(['categories', 0, '像元变化分区'], ['delta', 0, '末期与基期的盖度差']);
  const figures = images.map(([layer, index, title]) => {
    const canvas = document.createElement('canvas');
    canvas.width = 800;
    canvas.height = 472;
    drawMap(canvas, map, plot.geometry, layer, index);
    return '<figure><figcaption>' + escapeHtml(title) + '</figcaption><img alt="' + escapeHtml(title) +
      '" src="' + canvas.toDataURL('image/png') + '">' + mapLegend(map, layer) + '</figure>';
  }).join('');
  const page = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>矿绿先锋地块绿化评估报告</title>' +
    '<style>body{font:14px/1.6 system-ui,sans-serif;color:#152c3e;margin:32px auto;padding:0 20px;max-width:1020px}' +
    'h1,h2{line-height:1.2}h2{margin-top:30px}img{max-width:100%;display:block}figure{margin:0;break-inside:avoid;border:1px solid #b7c4cf;padding:10px}' +
    'figcaption{font-weight:650;margin-bottom:6px}.maps,.green-metrics{display:grid;grid-template-columns:1fr 1fr;gap:12px}' +
    '.green-source-image img{width:auto;height:auto;max-height:280px;image-rendering:pixelated}.green-source-info p{font-size:11px;margin:4px 0}' +
    '.green-legend{display:flex;gap:8px;flex-wrap:wrap;margin:7px 0;font-size:11px}.green-legend i{display:inline-block;width:10px;height:10px;' +
    'margin-right:3px;background:var(--swatch);print-color-adjust:exact}.green-metrics>div{border-bottom:1px solid #d7dfe5;padding:4px}' +
    'dd{margin:1px 0}table{width:100%;border-collapse:collapse;font-size:11px}td,th{border:1px solid #d7dfe5;padding:5px;text-align:left;' +
    'word-break:break-word}thead{display:table-header-group}tr{break-inside:avoid}@media print{body{margin:0;padding:0}button{display:none}}' +
    '@media(max-width:650px){.maps{grid-template-columns:1fr}}</style><body>' +
    '<button onclick="window.print()">打印报告</button><h1>矿绿先锋 · 地块绿化评估报告</h1><p>' +
    escapeHtml(plot.id + ' · ' + plot.name + ' · 评价日 ' + asOf) + '</p>' +
    '<h2>评估结果</h2>' + notice(greeningSummary(result)) +
    '<h2>覆盖度与复绿地图</h2><div class="maps">' + figures + '</div>' +
    '<h2>源影像</h2><div class="maps">' + sourceFigures(result) + '</div><h2>面积统计</h2>' +
    metricList(result.metrics || {}, observations.length) + sceneMetrics(observations) +
    '<h2>现场核查建议</h2>' + listNotes(renderRecommendations(result)) +
    zoneTable(result) + '<h2>影像日期与盖度估算</h2>' + notice(comparisonBasis(result)) +
    notice(calibrationText(result.calibration)) + listNotes(result.quality?.warnings || []) + provenanceTable(observations) + '<h2>下一生长季展望与历年预测误差</h2>' +
    (outlook ? outlookMarkup(outlook) : notice('更新影像后可查看下一生长季的预测。')) +
    (data?.missing_time_count ? '<p>采集时刻缺失 ' + data.missing_time_count + ' 条</p>' : '') +
    '</body></html>';
  downloadResult(new Blob([page], {type: 'text/html;charset=utf-8'}), plot, asOf, '绿化评估', 'html');
}

function downloadResult(blob, plot, asOf, name, extension) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = '矿绿先锋_' + plot.id.replace(/[^\w\u4e00-\u9fff-]/g, '_') + '_' + name + '_' + asOf + '.' + extension;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function savePatches(plot, asOf, result) {
  const areaBasis = '斑块面积按有效像元与监测边界的交叠面积折算，并扣除档案排除区。';
  const footprintBasis = '几何为 WGS84 像元外框，用于斑块定位。边缘面积已按监测边界裁剪。';
  const features = (result.patches?.features || []).map(feature => ({...feature, properties: {
    ...feature.properties, category_label: result.map.legend?.[feature.properties.category] || feature.properties.category,
    area_unit: 'ha', area_basis: areaBasis, geometry_note: footprintBasis,
  }}));
  const scenes = result.observations.map((observation, i) => {
    const selected = result.selected_scenes?.[i];
    return {scene_id: sceneId(selected || observation), acquired_utc: observation.acquired_utc ?? observation.datetime ?? selected?.acquired_at,
      platform: observation.provenance?.platform ?? selected?.platform, collection: selected?.collection,
      quality: observation.quality, qa_method: observation.provenance?.qa_method};
  });
  const payload = {...result.patches, type: 'FeatureCollection', features, metadata: {
    plot: {id: result.plot_id ?? plot.id, name: result.plot_name ?? plot.name, boundary_version: result.boundary_version},
    as_of: asOf, processing_version: result.processing_version, scenes, quality: result.quality,
    grid: {source_crs: result.map.source_crs, resolution_m: result.map.resolution_m},
    calibration: result.calibration, thresholds: result.thresholds, area: {unit: 'ha', basis: areaBasis,
      geometry_note: footprintBasis, common_valid_basis: '共同有效面积以全部所选场景均可用的陆地范围计算。', metrics: result.metrics},
  }};
  downloadResult(new Blob([JSON.stringify(payload, null, 2)], {type: 'application/geo+json;charset=utf-8'}),
    plot, asOf, '分区', 'geojson');
}

export function mountGreening(root, {api, plot, asOf, instance, toast}) {
  const view = q(root, '.green-workbench');
  const key = instance + ':' + plot.id;
  const prefs = choices.get(key) || {count: null, selected: [], hours: 'raw', calibration: {}, threshold: '', layer: null};
  choices.set(key, prefs);
  const control = q(view, '#green-control-status');
  const report = q(view, '[data-green=report]');
  const compare = q(view, '[data-green=compare]');
  const observationPanel = q(view, '#green-observation-panel');
  let data, result, exportableResult, scenes = [];
  let reporting = false;
  let request = 0, comparison = 0, initialized = false;
  report.disabled = compare.disabled = true;
  q(view, '#green-hours').value = prefs.hours;
  const windowControl = q(view, '#green-bin-control');
  const windowDate = q(view, '#green-bin-day');
  windowDate.max = asOf;
  windowControl.hidden = prefs.hours === 'raw';
  const useCalibration = q(view, '#green-calibration');
  const calibrate = q(view, '#green-calibration-controls');
  const sceneControls = q(view, '#green-scene-controls');

  function setExportResult(value) {
    exportableResult = value;
    report.disabled = !value;
    const patches = q(view, '[data-green=patches]');
    if (patches) patches.disabled = !value;
  }

  function invalidateComparison() {
    comparison++;
    setExportResult(null);
    compare.disabled = !scenes.length;
    control.textContent = '参数已修改。重新计算后可下载本次结果。';
  }

  function refreshControls() {
    sceneControls.innerHTML = '<label class="green-field">对比方式<select id="green-mode">' +
      [['1', '单景覆盖度'], ['2', '两景前后对比'], ['3', '三景保持与退化']].map(([value, label]) =>
        '<option value="' + value + '"' + (Number(value) === prefs.count ? ' selected' : '') + '>' + label + '</option>').join('') +
      '</select></label>' + Array.from({length: prefs.count}, (_, i) =>
        '<label class="green-field">' + (prefs.count === 1 ? '影像' : labels[i]) +
        '<select data-scene-index="' + i + '">' + sceneOptions(scenes, prefs.selected[i]) + '</select></label>'
      ).join('');
    compare.disabled = !scenes.length;
  }

  function renderCalibration(calibration) {
    const parameters = prefs.calibration;
    const suggested = calibration ? calibrationText(calibration) : '使用默认 NDVI 参照值。';
    calibrate.innerHTML = notice(suggested) +
      '<div class="green-numbers"><label class="green-field">裸土 NDVI<input id="green-soil" type="number" min="-1" max="1" step="0.001" value="' +
      escapeHtml(parameters.soil_ndvi ?? '') + '"></label><label class="green-field">全覆盖 NDVI<input id="green-vegetation" type="number" ' +
      'min="-1" max="1" step="0.001" value="' + escapeHtml(parameters.vegetation_ndvi ?? '') + '"></label></div>' +
      '<label class="green-field">样方资料<input id="green-evidence" maxlength="300" value="' +
      escapeHtml(parameters.source ?? '') + '" placeholder="样方编号、日期或判读资料"></label>' +
      '<label class="green-field">校准批次<input id="green-calibration-version" maxlength="80" value="' +
      escapeHtml(parameters.version ?? '') + '" placeholder="如调查日期或批次"></label>' +
      '<label class="green-field">本次复绿判据（%）<input id="green-threshold" min="0.1" max="100" step="0.1" type="number" value="' +
      escapeHtml(prefs.threshold) + '" placeholder="' + (plot.target_fvc != null ? fraction(plot.target_fvc) : '使用默认值') +
      '"></label><p class="green-note">按同期样方或影像判读填写裸土和全覆盖植被的 NDVI。留空时使用默认参照值。</p>' +
      '<button type="button" class="small" data-action="survey">登记现场样方观测</button>';
  }

  async function readObservations(initial = false) {
    const token = ++request;
    const hours = prefs.hours === 'raw' ? '6' : prefs.hours;
    const params = {plot_id: plot.id, as_of: asOf, hours};
    if (prefs.day > asOf) prefs.day = asOf;
    windowDate.value = prefs.day || asOf;
    if (params.hours === prefs.hours && prefs.day) params.day = prefs.day;
    if (!initial) observationPanel.innerHTML = notice('正在读取所选时间窗…');
    try {
      const value = await api(query('/api/v2/observations', params));
      if (!view.isConnected || token !== request) return;
      data = value;
      if (!prefs.day) prefs.day = (value.observations || []).map(row => row.beijing_time || row.datetime_local)
        .filter(Boolean).at(-1)?.slice(0, 10) || asOf;
      windowDate.value = prefs.day;
      if (!initialized) initializeScenes(value);
      if (prefs.hours !== 'raw' && params.day !== prefs.day) {
        await readObservations();
        return;
      }
      timestamps(view, data, prefs, asOf);
    } catch (error) {
      if (!view.isConnected || token !== request) return;
      observationPanel.innerHTML = notice(error.message, true);
      if (!initialized) {
        q(view, '#green-map-panel').innerHTML = notice(error.message, true);
        control.textContent = '可通过顶栏刷新重试。';
      }
    }
  }

  function initializeScenes(value) {
    initialized = true;
    scenes = [...(value.scenes || [])].sort(earlier);
    const available = new Set(scenes.map(sceneId));
    prefs.selected = prefs.selected.map(id => available.has(id) ? id : '');
    const suggested = defaultSelection(scenes, value.observations || []);
    if (!prefs.count || !prefs.selected.some(Boolean)) {
      prefs.selected = suggested;
      prefs.count = suggested.length || 1;
    }
    refreshControls();
    renderCalibration(value.calibration);
    if (prefs.selected.length >= prefs.count && prefs.selected.slice(0, prefs.count).every(Boolean)) runComparison();
    else if (!scenes.length) q(view, '#green-map-panel').innerHTML = notice('暂无可用于空间对比的影像。可到数据来源按监测边界检索和导入。') +
      '<button type="button" data-page="data">前往数据来源 ↗</button>';
    else q(view, '#green-map-panel').innerHTML = notice('选齐对比场景后计算。');
  }

  async function runComparison() {
    const scene_ids = prefs.selected.slice(0, prefs.count);
    const selections = scene_ids.map(id => scenes.find(scene => sceneId(scene) === id));
    const soil = q(calibrate, '#green-soil');
    const vegetation = q(calibrate, '#green-vegetation');
    const evidence = q(calibrate, '#green-evidence');
    const version = q(calibrate, '#green-calibration-version');
    const threshold = q(calibrate, '#green-threshold');
    if (!soil) return;
    if (selections.length !== prefs.count || selections.some(scene => !scene) || new Set(scene_ids).size !== scene_ids.length) {
      control.innerHTML = notice('请为每个时期选择不同的影像。', true);
      return;
    }
    if (selections.some((scene, index) => index > 0 && earlier(selections[index - 1], scene) >= 0)) {
      control.innerHTML = notice('请按采集时间从早到晚选择基期、本期和复查期。', true);
      return;
    }
    if ([soil, vegetation, threshold].some(input => !input.validity.valid)) {
      useCalibration.open = true;
      [soil, vegetation, threshold].every(input => input.reportValidity());
      return;
    }
    const calibrated = [soil, vegetation, evidence, version].some(input => input.value.trim());
    if (calibrated && (!soil.value || !vegetation.value || !evidence.value.trim() || !version.value.trim() || +soil.value >= +vegetation.value)) {
      useCalibration.open = true;
      control.innerHTML = notice('请填写样方资料、校准批次和两个 NDVI 值，裸土值应小于全覆盖值。', true);
      return;
    }
    prefs.calibration = calibrated ? {soil_ndvi: +soil.value, vegetation_ndvi: +vegetation.value,
      source: evidence.value.trim(), version: version.value.trim()} : {};
    prefs.threshold = threshold.value;
    const body = {plot_id: plot.id, scene_ids};
    if (calibrated) body.calibration = prefs.calibration;
    if (prefs.threshold !== '') body.threshold = +prefs.threshold / 100;
    const revision = ++comparison;
    setExportResult(null);
    compare.disabled = true;
    control.textContent = '正在计算逐像元覆盖度和共同有效范围…';
    try {
      const value = await api('/api/v2/compare', body);
      if (!view.isConnected || revision !== comparison) return;
      result = value;
      renderMaps(view, value, plot, prefs);
      const metrics = value.metrics || {};
      q(view, '#green-metric-panel').innerHTML = notice(greeningSummary(value)) + metricList(metrics, value.observations.length) +
        notice(comparisonBasis(value)) + notice(calibrationText(value.calibration)) + listNotes(value.quality?.warnings || []);
      const patches = zoneTable(value);
      const recommendations = renderRecommendations(value);
      q(view, '#green-analysis').innerHTML = panel('逐景覆盖度统计', 'green-per-scene', sceneMetrics(value.observations)) +
        panel('分区核查建议', 'green-recommendations', (listNotes(recommendations) || notice('可补充同季影像后再次比较。')) +
          (patches ? '<details><summary>斑块面积与位置</summary>' + patches + '</details>' : notice('变化斑块 0 个')),
          button('下载分区 GeoJSON', 'patches', 'small')) +
        '<details class="panel green-provenance"><summary>影像日期与有效像元占比</summary>' +
        provenanceTable(value.observations) + '</details>';
      control.textContent = '已完成 ' + value.observations.length + ' 景影像分析。';
      setExportResult(value);
    } catch (error) {
      if (!view.isConnected || revision !== comparison) return;
      control.innerHTML = notice(error.message, true);
      if (!result) q(view, '#green-map-panel').innerHTML = notice('本次未能生成地图。可调整场景后重试。');
    } finally {
      if (revision === comparison) compare.disabled = false;
    }
  }

  view.addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target) return;
    if (target.dataset.green === 'compare') runComparison();
    if (target.dataset.green === 'patches' && exportableResult) {
      savePatches(plot, asOf, exportableResult);
      toast('已下载本次分区 GeoJSON');
    }
    if (target.dataset.green === 'report' && exportableResult && !reporting) {
      const exportResult = exportableResult;
      reporting = true;
      try {
        const outlook = await outlookRequest;
        if (!view.isConnected || exportResult !== exportableResult) return;
        saveReport(plot, asOf, exportResult, outlook, data);
        toast('已下载可打印评价报告');
      } catch (error) {
        toast(error.message);
      } finally {
        reporting = false;
      }
    }
    if (target.dataset.layer && result) {
      prefs.layer = target.dataset.layer;
      renderMaps(view, result, plot, prefs);
      q(view, '[data-layer=' + prefs.layer + ']').focus();
    }
  });

  view.addEventListener('change', event => {
    const target = event.target;
    if (target.id === 'green-index-scene' && result) {
      prefs.indexScene = target.value;
      renderMaps(view, result, plot, prefs);
      q(view, '#green-index-scene').focus();
    }
    if (target.id === 'green-mode') {
      prefs.count = +target.value;
      refreshControls();
      q(view, '#green-mode').focus();
      invalidateComparison();
    }
    if (target.dataset.sceneIndex != null) {
      prefs.selected[+target.dataset.sceneIndex] = target.value;
      invalidateComparison();
    }
    if (target.id === 'green-hours') {
      prefs.hours = target.value;
      windowControl.hidden = prefs.hours === 'raw';
      readObservations();
    }
    if (target.id === 'green-bin-day' && target.value && target.reportValidity()) {
      prefs.day = target.value;
      readObservations();
    }
  });

  view.addEventListener('input', event => {
    if (calibrate.contains(event.target)) invalidateComparison();
  });

  const outlookRequest = api(query('/api/v2/outlook', {plot_id: plot.id, as_of: asOf})).then(value => {
    if (view.isConnected) q(view, '#green-outlook-panel').innerHTML = outlookMarkup(value);
    return value;
  }).catch(error => {
    if (view.isConnected) q(view, '#green-outlook-panel').innerHTML = notice(error.message, true);
  });
  readObservations(true);
}

export function discoveryView(selectPlot, asOf) {
  const yearStart = asOf.slice(0, 4) + '-01-01';
  return '<div class="green-discovery">' + panel('检索并导入卫星影像', 'green-discovery-panel',
    '<form id="green-discover-form" class="green-discover-form"><label class="green-field">历史网格或登记地块' + selectPlot +
    '</label><label class="green-field">产品目录<select name="source"><option value="sentinel-2">Copernicus · Sentinel-2 L2A</option>' +
    '<option value="hls">NASA Earthdata · HLS L30 / S30</option></select></label>' +
    '<label class="green-field">开始日期<input name="start" type="date" value="' + escapeHtml(yearStart) + '" required></label>' +
    '<label class="green-field">结束日期<input name="end" type="date" value="' + escapeHtml(asOf) + '" required></label>' +
    '<button type="submit" class="primary">检索影像</button></form><p class="green-note">检索范围截至顶栏评价日期。</p>' +
    '<div id="green-discovery-status" role="status"></div>' +
    '<div id="green-import-status" role="status"></div><div id="green-discovery-results"></div>',
    '<button type="button" class="small" data-page="greening">绿化评估 ↗</button>') + '</div>';
}

export function mountDiscovery(root, {api, plot, instance}) {
  const view = q(root, '.green-discovery');
  const key = instance + ':' + plot.id;
  const prefs = dataChoices.get(key) || {items: [], jobs: new Map()};
  dataChoices.set(key, prefs);
  const form = q(view, '#green-discover-form');
  const status = q(view, '#green-discovery-status');
  const jobs = q(view, '#green-import-status');
  const results = q(view, '#green-discovery-results');
  let searching = false;
  const intervals = new Map();
  const states = {running: '导入中', queued: '等待导入', succeeded: '已导入', failed: '导入失败', interrupted: '已中断'};
  for (const name of ['source', 'start', 'end']) if (prefs[name]) form.elements[name].value = prefs[name];

  function drawJobs() {
    jobs.innerHTML = [...prefs.jobs.values()].map(job => '<div class="green-job"><strong>' +
      escapeHtml(states[job.status] || job.status) + '</strong> · ' + escapeHtml(job.scene) +
      (job.status === 'failed' ? '<p>请重新导入或更换影像。部分 HLS 影像需使用 Earthdata 账号下载。</p>' : '') + '</div>').join('');
  }

  function drawResults() {
    results.innerHTML = table(['场景', '平台 / 产品', '采集时刻（UTC）', '导入'],
      prefs.items.map(item => {
        const job = prefs.jobs.get(item.id);
        const active = job && ['running', 'queued', 'succeeded'].includes(job.status);
        return ['<span class="green-scene-id">' + escapeHtml(sceneId(item)) + '</span>',
          escapeHtml([item.platform, item.collection].filter(Boolean).join(' / ') || missing),
          escapeHtml(utc(item.acquired_at || item.datetime)),
          '<button type="button" class="small" data-import-id="' + escapeHtml(item.id) + '"' +
            (active ? ' disabled' : '') + '>' + (active ? escapeHtml(states[job.status]) : '导入地块') + '</button>'];
      }), '该时间段未检索到覆盖地块的场景');
  }

  async function track(job, itemId) {
    if (!view.isConnected || !job.id) return;
    try {
      const update = await api(query('/api/v2/job', {id: job.id}));
      if (!view.isConnected) return;
      Object.assign(job, update);
      if (['running', 'queued'].includes(job.status)) intervals.set(itemId, setTimeout(() => track(job, itemId), 2300));
      drawJobs();
      drawResults();
    } catch (error) {
      if (!view.isConnected) return;
      Object.assign(job, {log: error.message});
      drawJobs();
      intervals.set(itemId, setTimeout(() => track(job, itemId), 5000));
    }
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (searching) return;
    const source = form.elements.source.value;
    const start = form.elements.start.value;
    const end = form.elements.end.value;
    if (start > end) {
      status.innerHTML = notice('开始日期需早于或等于结束日期。', true);
      return;
    }
    searching = true;
    const button = form.querySelector('button[type=submit]');
    button.disabled = true;
    results.innerHTML = '';
    status.textContent = '正在查询产品目录…';
    try {
      const data = await api('/api/v2/discover', {source, plot_id: plot.id, start, end, limit: 25});
      if (!view.isConnected) return;
      Object.assign(prefs, {source, start, end, items: data.items || []});
      status.textContent = '找到 ' + prefs.items.length + ' 景影像。';
      drawResults();
    } catch (error) {
      if (view.isConnected) status.innerHTML = notice(error.message, true);
    } finally {
      searching = false;
      button.disabled = false;
    }
  });

  results.addEventListener('click', async event => {
    const button = event.target.closest('button[data-import-id]');
    if (!button) return;
    const item = prefs.items.find(candidate => candidate.id === button.dataset.importId);
    if (!item) return;
    button.disabled = true;
    const job = {status: 'queued', scene: sceneId(item)};
    prefs.jobs.set(item.id, job);
    drawJobs();
    try {
      const data = await api('/api/v2/import', {plot_id: plot.id, source: item.source, id: item.id});
      Object.assign(job, data);
      if (view.isConnected) track(job, item.id);
    } catch (error) {
      Object.assign(job, {status: 'failed', log: error.message});
    } finally {
      if (view.isConnected) {
        drawJobs();
        drawResults();
      }
    }
  });

  if (prefs.items.length) drawResults();
  drawJobs();
  for (const [itemId, job] of prefs.jobs) if (['running', 'queued'].includes(job.status) && !intervals.has(itemId)) track(job, itemId);
}


function comparisonBasis(result) {
  const {thresholds = {}} = result;
  const threshold = thresholds.transition_fvc;
  const minDelta = thresholds.min_delta_pp ?? thresholds.min_change_pp;
  const resolution = result.observations[0]?.provenance?.resolution_m;
  return [threshold == null ? '' : '复绿判据 ' + fraction(threshold),
    minDelta == null ? '' : '变化确认门槛 ' + unit(minDelta, ' 个百分点', 1),
    resolution == null ? '' : '分析网格 ' + unit(resolution, ' m', 0),
    thresholds.min_patch_ha == null ? '' : '最小斑块 ' + unit(thresholds.min_patch_ha, ' ha', 3)].filter(Boolean).join(' · ');
}

