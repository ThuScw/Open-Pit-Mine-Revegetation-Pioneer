import {sampleDescription} from './local-samples.js';
import {zonePicker} from './regions.js';
import {mountBriefMap} from './brief-map.js';

const figure = (value, digits=2) => Number.isFinite(value) ? value.toFixed(digits) : '—';
const metric = (label, value, unit, tone='', signed=false) => `<div class="brief-metric ${tone}">
  <span>${label}</span><strong>${signed && value > 0 ? '+' : ''}${figure(value)}${Number.isFinite(value) ? ` <small>${unit}</small>` : ''}</strong>
</div>`;

export function briefSummary(data) {
  if(data.local)return sampleDescription(data.local);
  const {snap, spectral} = data;
  if (snap?.common_ha > 0 && Number.isFinite(snap?.delta?.mean) &&
      Number.isFinite(snap.before?.mean) && Number.isFinite(snap.after?.mean)) {
    const before = figure(snap.before.mean), after = figure(snap.after.mean);
    return '两期共同观测 ' + figure(snap.common_ha) + ' 公顷，平均植被盖度' +
      (before === after ? '均为 ' + before + '%' :
        '从 ' + before + '% ' + (snap.delta.mean > 0 ? '升至 ' : '降至 ') + after + '%') + '。';
  }
  if (Number.isFinite(spectral?.observed_ha) && spectral.observed_ha > 0) {
    return '两期共同观测 ' + figure(spectral.observed_ha) + ' 公顷，可在地图查看光谱变化范围。';
  }
  if(data.scope?.eligible===false && !data.settings?.unit_id)
    return '仅定位 · '+data.scope.zone+' · 设计面积 '+figure(data.scope.design_ha,4)+' 公顷';
  return '请选择有共同观测区的时段。';
}

function dashboard(data) {
  const {snap, spectral} = data;
  const usable = Number.isFinite(snap?.delta?.mean) && snap.common_ha > 0;
  const hasSpectral = Number.isFinite(spectral.observed_ha);
  const threshold = figure(data.change_pp, 0);
  const result = document.createElement('div');
  result.className = 'brief-dashboard';
  result.innerHTML = `
    ${usable ? `<section class="brief-metrics" aria-label="盖度变化">
        <div class="metric-heading"><h2>盖度变化</h2><span>10 米 · pp 为百分点</span></div>
          ${metric('平均变化', snap.delta.mean, 'pp', snap.delta.mean < 0 ? 'tone-loss' : 'tone-gain', true)}
          ${metric('共同观测面积', snap.common_ha, 'ha')}
          ${metric('增加 ≥ ' + threshold + ' pp', snap.gain_ha, 'ha', 'tone-gain')}
          ${metric('减少 ≥ ' + threshold + ' pp', snap.loss_ha, 'ha', 'tone-loss')}
      </section>` : ''}
    <section class="brief-map-panel" aria-label="分区地图">
      <header class="console-panel-head">
        <div><h2>分区变化图</h2><p data-map-dates></p></div>
        <div class="brief-layers" role="group" aria-label="地图图层">
          <button type="button" data-layer="analysis" aria-pressed="true">边界与斑块</button>
          <button type="button" data-layer="satellite" aria-pressed="false">卫星底图</button>
        </div>
      </header>
      <div class="brief-grid-bar"><label class="brief-map-source sat-date">Sentinel-2 <select aria-label="分区真彩影像日期" data-photo></select></label></div><div class="brief-map-window">
        <canvas tabindex="0" aria-label="所选范围的卫星地图。方向键平移，加减键缩放，零键重置"></canvas>
        <div class="brief-north" aria-hidden="true">↑<small>N</small></div>
        <div class="brief-map-tools" aria-label="地图缩放">
          <button type="button" data-map="in" aria-label="放大分区地图">+</button>
          <button type="button" data-map="out" aria-label="缩小分区地图">−</button>
          <button type="button" data-map="reset" aria-label="重置分区地图">⌂</button>
        </div>
        <span class="brief-map-scale" data-map-scale></span>
      </div>
      <div class="brief-map-legend">
        <span><i class="map-boundary"></i>所选地块</span>
        ${data.map_patches.length ? '<span><i class="map-gain"></i>增强候选</span><span><i class="map-loss"></i>减弱候选</span><span><i class="map-gap"></i>缺测范围</span>' : '<span>观测范围</span>'}
        <span class="brief-resolution">${data.map_patches.length ? '光谱变化 · 20 m' : '真彩底图 · 10 m'}</span>
      </div>
    </section>
    <aside class="brief-side">
      <section class="brief-read">
        <div class="brief-read-heading"><h2>两期植被盖度</h2><span>10 m</span></div>
        ${usable ? `<div class="brief-bars">
          <div><span>基期覆盖度</span><strong>${figure(snap.before.mean)}%</strong><meter min="0" max="100" value="${snap.before.mean}" aria-label="基期平均覆盖度"></meter></div>
          <div><span>评估期覆盖度</span><strong>${figure(snap.after.mean)}%</strong><meter min="0" max="100" value="${snap.after.mean}" aria-label="评估期平均覆盖度"></meter></div>
        </div><p class="brief-observation"><span>未配对面积</span><strong>${figure(snap.missing_ha)} <small>ha</small></strong></p>` :
          '<p class="brief-missing">选择标有“盖度”的时段，查看两期平均盖度。</p>'}
      </section>
      <section class="brief-read">
        <div class="brief-read-heading"><h2>光谱变化</h2><span>20 m</span></div>
        ${hasSpectral ? `<div class="brief-spectral">
          ${metric('共同观测面积', spectral.observed_ha, 'ha')}
          ${metric('增强候选', spectral.increase_candidate_ha, 'ha', 'tone-gain')}
          ${metric('减弱候选', spectral.decrease_candidate_ha, 'ha', 'tone-loss')}
        </div>` : '<p class="brief-missing">选择标有“斑块”的时段，查看增强和减弱区域。</p>'}
      </section>
    </aside>`;
  if(data.local){
    const sample=data.local, p=sample.comparison;
    const side=result.querySelector('.brief-side');
    side.innerHTML=`<section class="brief-read"><div class="brief-read-heading"><h2>样本平均盖度</h2><span>10 m</span></div>
      <div class="brief-bars">${[['基期',p.before_pct],['评估期',p.after_pct]].map(([label,value])=>
        '<div><span>'+label+'</span><strong>'+figure(value)+'%</strong><meter min="0" max="100" value="'+value+'" aria-label="'+label+'平均盖度"></meter></div>').join('')}</div>
      <p class="brief-observation"><span>变化</span><strong>${p.delta_pp>0?'+':''}${figure(p.delta_pp)} <small>个百分点</small></strong></p></section>
      <section class="brief-read"><div class="brief-read-heading"><h2>配对像元</h2><span>${p.n} / ${sample.total}</span></div>
      <p class="brief-missing">30 米内检验 ${p.tested} 个位置，${p.positions} 个达到观测要求。平均变化 ${figure(p.shift_min_pp)} 至 ${figure(p.shift_max_pp)} 个百分点。</p>
      <a class="sample-link" href="#xilutian?zone_id=${encodeURIComponent(data.settings.zone_id)}&period=${encodeURIComponent(p.id)}">查看配对位置 ↗</a></section>`;
    result.querySelector('[data-map-dates]').textContent=p.label+' · '+sample.label;
    result.querySelector('.console-panel-head h2').textContent='局部观测位置';
    result.querySelector('[data-layer="analysis"]').textContent='边界与样本';
    result.querySelector('.brief-map-legend').innerHTML='<span><i class="map-boundary"></i>所选地块</span><span class="sample-dots">配对像元中心</span><span>Sentinel-2 · 10 米</span>';
    return result;
  }
  if(data.scope.eligible===false && !data.settings.unit_id){
    const side=result.querySelector('.brief-side');
    side.innerHTML='<section class="brief-read"><div class="brief-read-heading"><h2>地块概况</h2><span>仅定位</span></div>'+
      '<div class="brief-bars"><p data-design-name></p><p>设计面积 '+figure(data.scope.design_ha,4)+' 公顷</p>'+
      '<a href="#xilutian?zone_id='+encodeURIComponent(data.settings.zone_id)+'">查看工程边界 ↗</a></div></section>';
    side.querySelector('[data-design-name]').textContent=data.scope.zone;
    result.querySelector('[data-map-dates]').textContent='工程位置';
    return result;
  }
  const times = days => days.length > 2 ? days[0].slice(0,4)+' 年 '+days.length+' 景' : days.join('、');
  result.querySelector('[data-map-dates]').textContent = data.before.length && data.after.length
    ? times(data.before) + ' 至 ' + times(data.after) : '无可配对观测';
  return result;
}

export async function mountBrief(view, api, isCurrent, route) {
  view.innerHTML = `<div class="brief-shell"><div class="brief-intro"><div><h1>矿坑复绿评估简报</h1><p data-headline>正在汇总观测结果…</p></div>
    <div class="brief-links"><button data-page="field" disabled>现场植被观测</button><button data-page="remote" disabled>覆盖与精度</button><button data-page="inspection" disabled>斑块复核</button></div></div>
    <form class="brief-controls" aria-label="简报范围与时段"><label>评估分区<select name="zone_id" disabled></select></label><label>监测范围<select name="unit_id" disabled></select></label><label>基期与评估期<select name="period" disabled></select></label>
    <div class="brief-downloads"><a data-save download>下载简报 <span aria-hidden="true">↓</span></a><a data-json download>下载评估数据</a></div></form>
    <div class="brief-ai" hidden><div><b>评估解读</b><span data-provider></span><p data-response role="status"></p></div>
      <button type="button" data-generate>生成解读</button></div>
    <p data-brief-status role="status"></p><div data-body aria-busy="true"></div></div>`;
  const ai = view.querySelector('.brief-ai');
  const generate = ai.querySelector('[data-generate]');
  const response = ai.querySelector('[data-response]');
  const form = view.querySelector('form');
  const body = view.querySelector('[data-body]');
  const status = view.querySelector('[data-brief-status]');
  const links = [...view.querySelectorAll('.brief-links button')];
  const downloads = [...form.querySelectorAll('a')];
  let request = 0;
  let settings;
  let disposeMap = () => {};
  route.onDispose(() => disposeMap());
  function showNarrative(info) {
    ai.hidden = !info;
    if (!info) return;
    ai.querySelector('[data-provider]').textContent = info.channel === '外部 API' ? '外部服务' : info.channel ? '本机生成' : '';
    generate.disabled = ['unsupported','unavailable'].includes(info.status);
    generate.textContent = info.channel === '外部 API' ? '发送汇总并生成' : info.status === 'ready' ? '重新生成' : '生成解读';
    const recommendation = info.text?.split('。').find(sentence => sentence.startsWith('建议'));
    const prompt = info.status === 'ready'
      ? (recommendation ? recommendation + '。' : info.text)
      : '本期盖度变化与重点核查区域';
    response.textContent = info.message || (info.channel === '外部 API'
      ? (info.status === 'ready' ? prompt + ' ' : '') + '发送至外部服务的内容包括分区代码、采集日期和汇总指标。'
      : prompt);
  }
  generate.onclick = async () => {
    const seq = request;
    generate.disabled = true;
    response.textContent = '正在撰写本期结论和核查建议…';
    try {
      const info = await api('/api/pro/report/generate', settings);
      if (seq!==request || !isCurrent()) return;
      if (info.status==='ready') return await load(settings);
      response.textContent = info.message || '请稍后重新生成。';
    } catch (error) {
      if (seq===request && isCurrent()) response.textContent = '生成未完成，请稍后重试。';
    } finally {
      if (seq===request && isCurrent()) generate.disabled = false;
    }
  };

  function options(name, items, selected) {
    const control = form.elements[name];
    control.replaceChildren(...items.map(([value, label]) => new Option(label, value, false, selected === value)));
    control.disabled = items.length < 2;
  }

  function bindLinks(data, selected, file) {
    const {zone_id, unit_id} = data.settings;
    const scope = unit_id ? {zone_id, unit_id} : {zone_id};
    const dates = [...data.before, ...data.after].sort();
    const destinations = {
      field: dates.length ? {...scope, from_date:dates[0], to_date:dates.at(-1)} : scope,
      remote: {...scope, pair_id:data.local?.comparison.id ?? data.cover_pair_id ?? ''},
      inspection: {...scope, period_id:data.inspection_period_id ?? ''},
    };
    for (const button of links) {
      button.dataset.route = new URLSearchParams(destinations[button.dataset.page]);
      button.disabled = false;
    }
    for (const [index, action, suffix] of [[0, 'document', '简报.html'], [1, 'summary', '评估数据.json']]) {
      const link = downloads[index];
      link.href = '/api/pro/report/' + action + '?' + selected;
      link.download = file + '_绿化修复评估' + suffix;
    }
  }

  async function load(params, fallback = false) {
    const current = ++request;
    ai.hidden = true;
    const query = new URLSearchParams(Object.entries(params).filter(([,value])=>value));
    if (fallback) query.set('fallback_period', '1');
    body.setAttribute('aria-busy', 'true');
    disposeMap();
    body.replaceChildren();
    view.querySelector('[data-headline]').textContent = '正在汇总所选区域的观测结果…';
    status.textContent = '正在汇总观测结果…';
    links.forEach(button => { button.disabled = true; });
    downloads.forEach(link => link.removeAttribute('href'));
    form.elements.unit_id.disabled = form.elements.period.disabled = true;
    try {
      const data = await api('/api/pro/report/preview?' + query);
      if (!isCurrent() || current !== request) return;
      const article = new DOMParser().parseFromString(data.html, 'text/html').querySelector('article');
      settings = data.settings;
      showNarrative(!data.scope.eligible && !settings.unit_id ? null : data.narrative);
      options('zone_id', data.zones.map(z => [z.id,z.name]), settings.zone_id);
      zonePicker(form.elements.zone_id);
      options('unit_id', [['',data.local?.label || '整个地块'], ...data.units.map(u => [u.id,u.name])], settings.unit_id || '');
      const datesLabel = dates => dates.length>2 ? dates[0].slice(0,4)+' 年 '+dates.length+' 景' : dates.join('、');
      options('period', data.periods.length ? data.periods.map(p => [p.id, p.id.startsWith('local-')?p.label+' · 样本盖度':(p.label ? p.label.replaceAll('固定足迹','共同观测区').replace('盛夏全过境 · 逐像元中位数','盛夏多景合成 · 盖度中位数')+' · ' : '')+datesLabel(p.before)+' 至 '+datesLabel(p.after)+
        ' · '+[p.cover && '盖度', p.patches && '斑块'].filter(Boolean).join(' / ')]) : [['',data.scope.eligible?'无可配对观测':'地块概况']], settings.period || '');
      const selected = Object.fromEntries(Object.entries(settings).filter(([,value]) => value));
      route.saveRoute(selected);
      const zoneName = data.zones.find(z => z.id === settings.zone_id).name;
      const unitName = data.units.find(unit => unit.id === settings.unit_id)?.name;
      const periodLabel = data.periods.find(period => period.id === settings.period)?.label;
      const dates = [...data.before, ...data.after].sort();
      const file = [zoneName, unitName, periodLabel, dates.length ? dates[0] + '至' + dates.at(-1) : '地块概况']
        .filter(Boolean).map(part => part.replace(/[<>:"/\\|?*]/g, '_').slice(0, 45)).join('_');
      bindLinks(data, new URLSearchParams(selected), file);
      view.querySelector('[data-headline]').textContent = briefSummary(data);
      const summary = dashboard(data);
      body.replaceChildren(summary, article);
      const annual = data.seasonal_check;
      if (!data.cover_pair_id?.startsWith('summer_census') && Number.isFinite(annual?.delta?.mean)) {
        const compare = document.createElement('div');
        compare.className = 'brief-season';
        const note = document.createElement('span');
        note.textContent = '盛夏多景对照 · 共同观测 '+figure(annual.common_ha)+' 公顷，平均盖度变化 '+
          (annual.delta.mean>0?'+':'')+figure(annual.delta.mean)+' 个百分点。';
        const switchPeriod = document.createElement('button');
        switchPeriod.type = 'button';
        switchPeriod.textContent = '查看盛夏合成结果 →';
        switchPeriod.onclick = () => load({...settings,period:settings.period?.endsWith('_2026') ? 'opt-summer_census_2026' : 'opt-summer_census'});
        compare.append(note,switchPeriod);
        body.prepend(compare);
      }
      disposeMap = mountBriefMap(summary, data);
      status.textContent = params.period && params.period !== settings.period
        ? '已按所选范围更新时段。' : '';
    } catch (error) {
      if (!isCurrent() || current !== request) return;
      const retry = document.createElement('button');
      retry.type = 'button';
      view.querySelector('[data-headline]').textContent = '请选择分区和时段。';
      retry.textContent = settings ? '恢复上一次简报' : '重新加载';
      retry.onclick = () => load(settings ? Object.fromEntries(Object.entries(settings).filter(([,value]) => value)) : params);
      status.replaceChildren(document.createTextNode('简报读取失败。' + error.message + ' '), retry);
    } finally {
      if (isCurrent() && current === request) body.setAttribute('aria-busy', 'false');
    }
  }
  form.onsubmit = event => event.preventDefault();
  form.onchange = event => {
    const params = {zone_id:form.elements.zone_id.value};
    if (event.target.name !== 'zone_id' && form.elements.unit_id.value) params.unit_id = form.elements.unit_id.value;
    if (form.elements.period.value) params.period = form.elements.period.value;
    load(params, event.target.name !== 'period');
  };
  const initial = Object.fromEntries(['zone_id','unit_id','period'].filter(key => route.params.get(key)).map(key => [key,route.params.get(key)]));
  await load(initial);
}
