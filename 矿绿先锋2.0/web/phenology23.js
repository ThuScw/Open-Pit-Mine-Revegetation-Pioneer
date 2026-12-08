const endpoint = '/api/pro/remote/phenology';
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]));
const num = (value, digits=2) => value == null ? '—' : Number(value).toFixed(digits);
const pct = value => value == null ? '—' : num(100 * value, 1) + '%';
const colors = ['#738290','#c99a75','#a8cb76','#32865f','#fee5a7','#e98573'];
const methods = {multi:'春夏秋联合', summer:'盛夏多光谱', ndvi:'训练折重拟合 NDVI'};

function table(headers, body) {
  const cells = (tag, row) => row.map(text => '<' + tag + '>' + esc(text) + '</' + tag + '>').join('');
  return '<div class="remote-table"><table><thead><tr>' + cells('th', headers) + '</tr></thead><tbody>' +
    body.map(row => '<tr>' + cells('td', row) + '</tr>').join('') + '</tbody></table></div>';
}

function draw(canvas, map) {
  const bitmap = document.createElement('canvas');
  bitmap.width = map.width;
  bitmap.height = map.height;
  const raw = atob(map.values);
  const ctx = bitmap.getContext('2d');
  const pixels = ctx.createImageData(map.width, map.height);
  const rgba = colors.map(color => [1,3,5].map(i => parseInt(color.slice(i, i + 2), 16)).concat(255));
  for (let i = 0; i < raw.length; i++) pixels.data.set(rgba[raw.charCodeAt(i)], i * 4);
  ctx.putImageData(pixels, 0, 0);
  const out = canvas.getContext('2d');
  out.fillStyle = '#172833';
  out.fillRect(0, 0, canvas.width, canvas.height);
  out.imageSmoothingEnabled = false;
  const scale = Math.min((canvas.width - 12) / map.width, (canvas.height - 12) / map.height);
  out.drawImage(bitmap, (canvas.width - map.width * scale) / 2, (canvas.height - map.height * scale) / 2,
    map.width * scale, map.height * scale);
}

function transfer(study, scope) {
  const output = [];
  const classRows = [];
  const decisions = [];
  for (const [year, areas] of Object.entries(study.transfer)) {
    const area = areas[scope];
    const ci = area.binary_spatial_interval?.interval95;
    const decision = area.screening_decision;
    const fails = decision.classes_failing_screen;
    const multi = area.methods.multi.paired_three_class;
    let explanation = fails.length ? '。薄弱类别为 ' + fails.join('、') : '';
    const allTree = multi.pairs && multi.classes[2].prediction_n === multi.pairs;
    if (allTree) {
      explanation += '。多季模型把 ' + multi.pairs + ' 个共同样本全判为树木冠层，其中 Landsat 年度图有 ' +
        multi.classes[0].reference_n + ' 个背景、' + multi.classes[1].reference_n + ' 个低植被';
    }
    decisions.push(year + ' 年多季模型，' + decision.status + explanation);
    for (const [key, item] of Object.entries(area.methods)) {
      output.push([year, methods[key], area.eligible_landsat_cells, item.assigned_cells, item.missing_cells,
        item.unsupported_training_cells, item.abstained_cells, area.paired_cells, pct(item.paired_binary.agreement),
        ci?.[key]?.map(pct).join(' 至 ') || '—', pct(item.paired_three_class?.agreement),
        pct(item.correct_with_all_eligible_denominator)]);
      for (const row of (item.paired_three_class || item.paired_binary).classes) {
        classRows.push([year, methods[key], row.class, row.reference_n, row.prediction_n,
          pct(row.precision), pct(row.recall)]);
      }
    }
  }
  return '<p>' + decisions.map(esc).join('。') + '。</p>' +
    '<p class="remote-note">宽类别筛查要求每类参照和制图样本各至少 30 个，查准及查全均达到 60%。NDVI 提供植被二类对照。末列将所有可比较地类像元计入分母。</p>' +
    table(['年份', '模型', '可比较地类像元', '已判定', '缺测', '训练支持不足', '未定', '三法共同像元', '植被二类一致率',
      '二类空间区间', '宽类别一致率', '正确判定／可比较'], output) +
    '<details><summary>逐类查准与查全</summary>' + table(['年份', '模型', '类别', '参照样本',
      '制图样本', '查准', '查全'], classRows) + '</details>';
}

function spectral(study) {
  const contrast = study.summer_spectral_contrast;
  const labels = {red:'红光反射率', nir:'近红外反射率', ndvi:'NDVI'};
  return '<p class="remote-note">' + esc(contrast.dates.join(' 对 ')) + '。' + esc(contrast.interpretation) + '</p>' +
    table(['稳定背景类', '20 m 共同像元', '指标', '2021 均值', '2025 均值', '均值变化'],
      contrast.groups.flatMap(item => Object.entries(item.metrics || {}).map(([key, m]) =>
        [study.classes[item.group], item.paired_20m_pixels, labels[key], num(m.before_mean, 3),
          num(m.after_mean, 3), num(m.mean_difference, 3)])));
}

function phase(study, scope) {
  const matches = study.phase.comparisons.map(item => {
    const s = item.zones?.[scope];
    return [study.classes[item.group], item.before_date, item.calendar_after, item.after_date || '—',
      item.stage || '—', num(item.phase_gap, 3), pct(item.reference_common_share), item.status,
      num(s?.triple_ha), num(s?.calendar_change_pp), num(s?.phase_change_pp)];
  });
  const yearRows = Object.entries(study.phase.tracks).flatMap(([year, byClass]) =>
    Object.entries(byClass).map(([key, track]) => [year, study.classes[key], track.days.length,
      track.days.filter(item => item.cover_pct != null).length, track.peak_observation || '—',
      num(track.amplitude_pp), track.status]));
  const dates = Object.entries(study.phase.tracks).flatMap(([year, byClass]) =>
    Object.entries(byClass).flatMap(([key, track]) => track.days.map(item => [year, study.classes[key], item.date,
      item.valid_cells, pct(item.support_fraction), num(item.cover_pct), num(item.relative_phase, 3), item.stage || '—'])));
  return table(['参照类', '基期', '按日历', '按相位', '阶段', '相位差', '参照共同占比', '匹配状态',
    '分区三景共同 ha', '日历变化 pp', '相位变化 pp'], matches) +
    '<details><summary>各年物候轨迹的观测支持</summary>' + table(['年', '参照类', '窗内景数', '有效景数',
      '高点观测', '振幅 pp', '状态'], yearRows) + '</details>' +
    '<details><summary>逐景参考绿度与归一化相位</summary>' + table(['年', '参照类', '日期', '有效像元',
      '参照有效占比', 'FCOVER 中位数 %', '相位', '阶段'], dates) + '</details>';
}

export async function mountPhenology(view, api, isCurrent) {
  view.innerHTML = '<p role="status">正在读取分类和物候结果…</p>';
  try {
    const study = await api(endpoint);
    if (!isCurrent()) return;
    const studyZones = {'near_mine':'矿区及邻近参照', 'west-28-5':'西端帮（28-5）',
      'west-conservation':'西端帮保护保育', 'east-end':'东端帮', 'south-w500-e3000':'南帮 W500–E3000',
      'service-yard':'服务厂保护保育'};
    view.innerHTML = `<h3>20 m 宽类别图</h3>
      <p class="remote-note">模型用 2021 WorldCover 分组作训练标签。每个图块排除对应的 400 m 区块及其 80 m 缓冲内的训练样本；2025 推理沿用同一组 2021 训练样本。多季模型采用盛夏红边、土壤及绿度信号与春秋绿度差。</p>
      <div class="remote-tools"><label>年份和方法<select data-p="map"></select></label><a data-p="download" download>下载带质量波段的 GeoTIFF</a></div>
      <p class="remote-note" data-p="dates"></p>
      <canvas width="750" height="340" data-p="canvas" aria-label="按 20 m 原生支持发布的宽植被类别图"></canvas>
      <div class="remote-legend" data-p="legend"></div>
      <details><summary>各核心区分类与质量面积</summary><section data-p="areas"></section></details>
      <h3>30 m Landsat 年度图迁移检验</h3>
      <p class="remote-note">使用独立传感器 Landsat 的两期年度地类检验宽类别一致性。统一到 CLCD 原生 30 m 网格，要求光学有效覆盖至少 80%、主类面积至少 75%。两种光谱模型与 NDVI 的二类对照共享相同像元。年度地类含跨季聚合和分类误差，群落定量需独立现场证据。</p>
      <label>统计范围<select data-p="scope"></select></label><section data-p="transfer"></section>
      <details><summary>稳定地类的过境光谱差异</summary>${spectral(study)}</details>
      <h3>本地宽类物候与同相位对照</h3>
      <p class="remote-note">在设计核心外 150 m 以上，寻找两期 Landsat 与 2021 WorldCover 宽类一致的参照像元。每景须覆盖固定参照至少 70%，用相邻且间隔不超过 28 天的观测平滑，再按年内 P10 与 P90 归一化。按上升、高绿、回落同阶段及相位差选景，日期差 45 天仅作上限。分区内两种选景的覆盖变化在相同的三景共同足迹上比较。</p>
      <label>分区变化对照<select data-p="phase-scope"></select></label><section data-p="phase"></section>`;
    const at = name => view.querySelector('[data-p="' + name + '"]');
    const option = (id, label) => '<option value="' + esc(id) + '">' + esc(label) + '</option>';
    at('map').innerHTML = study.maps.map(item => option(item.id, item.year + ' · ' + methods[item.method])).join('');
    at('map').value = '2021_multi';
    at('scope').innerHTML = Object.keys(study.transfer['2025']).map(id => option(id, studyZones[id] || id)).join('');
    at('phase-scope').innerHTML = Object.keys(study.transfer['2025']).filter(id => id !== 'near_mine')
      .map(id => option(id, studyZones[id] || id)).join('');
    at('phase-scope').value = 'south-w500-e3000';
    let token = 0;
    at('map').onchange = async () => {
      const nonce = ++token;
      const item = study.maps.find(entry => entry.id === at('map').value);
      const mapQuery = '?map_id=' + encodeURIComponent(item.id);
      at('download').href = endpoint + '/raster.tif' + mapQuery;
      at('download').download = item.id + '.tif';
      at('dates').textContent = '输入 ' + item.dates.join('、') + ' · 比较共同足迹 ' + item.footprint_dates.join('、');
      at('legend').innerHTML = Object.entries(study.classes).filter(([key]) => key !== '3' || item.method !== 'ndvi')
        .map(([key, label]) => '<span><i style="background:' + colors[key] + '"></i>' +
          (key === '2' && item.method === 'ndvi' ? '植被' : esc(label)) + '</span>').join('');
      const keys = Object.keys(study.classes).filter(key => key !== '3' || item.method !== 'ndvi');
      at('areas').innerHTML = table(['核心区', '范围 ha', ...keys.map(key => (
        key === '2' && item.method === 'ndvi' ? '植被' : study.classes[key]) + ' ha')],
        Object.entries(item.zones).map(([id, zone]) => [studyZones[id] || id, num(zone.area_ha),
          ...keys.map(key => num(zone.class_area_ha[key]))]));
      try {
        const map = await api(endpoint + '/map' + mapQuery);
        if (isCurrent() && nonce === token) draw(at('canvas'), map);
      } catch (error) {
        if (isCurrent() && nonce === token) at('dates').textContent = error.message;
      }
    };
    at('scope').onchange = () => { at('transfer').innerHTML = transfer(study, at('scope').value); };
    at('phase-scope').onchange = () => { at('phase').innerHTML = phase(study, at('phase-scope').value); };
    at('map').onchange();
    at('scope').onchange();
    at('phase-scope').onchange();
  } catch (error) {
    if (isCurrent()) view.textContent = error.message;
  }
}
