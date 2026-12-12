import {mountBriefMap} from './brief-map.js';

const figure = (value, digits=2) => Number.isFinite(value) ? value.toFixed(digits) : '—';
const metric = (label, value, unit, tone='', signed=false) => `<div class="brief-metric ${tone}">
  <span>${label}</span><strong>${signed && value > 0 ? '+' : ''}${figure(value)}${Number.isFinite(value) ? ` <small>${unit}</small>` : ''}</strong>
</div>`;

function dashboard(data) {
  const {snap, spectral} = data;
  const usable = Number.isFinite(snap?.delta?.mean) && snap.common_ha > 0;
  const hasSpectral = Number.isFinite(spectral.observed_ha);
  const threshold = figure(data.change_pp, 0);
  const result = document.createElement('div');
  result.className = 'brief-dashboard';
  result.innerHTML = `
    ${usable ? `<section class="brief-metrics" aria-label="盖度变化">
        <div class="metric-heading"><h2>盖度变化</h2><span>SNAP FCOVER · 10 m</span></div>
          ${metric('平均变化', snap.delta.mean, 'pp', snap.delta.mean < 0 ? 'tone-loss' : 'tone-gain', true)}
          ${metric('共同有效面积', snap.common_ha, 'ha')}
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
      <div class="brief-map-window">
        <canvas tabindex="0" aria-label="所选范围的卫星地图。方向键平移，加减键缩放，零键重置"></canvas>
        <div class="brief-north" aria-hidden="true">↑<small>N</small></div>
        <div class="brief-map-tools" aria-label="地图缩放">
          <button type="button" data-map="in" aria-label="放大分区地图">+</button>
          <button type="button" data-map="out" aria-label="缩小分区地图">−</button>
          <button type="button" data-map="reset" aria-label="重置分区地图">⌂</button>
        </div>
        <span class="brief-map-scale" data-map-scale></span>
        <span class="brief-map-source">Sentinel-2 · 2025-07-11</span>
      </div>
      <div class="brief-map-legend">
        <span><i class="map-boundary"></i>参考边界</span>
        ${data.map_patches.length ? '<span><i class="map-gain"></i>增强候选</span><span><i class="map-loss"></i>减弱候选</span><span><i class="map-gap"></i>缺测范围</span>' : '<span>当前时段显示空间边界</span>'}
        <span class="brief-resolution">${data.map_patches.length ? '光谱变化候选 · 20 m' : '2025-07-11 真彩底图'}</span>
      </div>
    </section>
    <aside class="brief-side">
      <section class="brief-read">
        <div class="brief-read-heading"><h2>双期覆盖度</h2><span>10 m</span></div>
        ${usable ? `<div class="brief-bars">
          <div><span>基期覆盖度</span><strong>${figure(snap.before.mean)}%</strong><meter min="0" max="100" value="${snap.before.mean}" aria-label="基期平均覆盖度"></meter></div>
          <div><span>评估期覆盖度</span><strong>${figure(snap.after.mean)}%</strong><meter min="0" max="100" value="${snap.after.mean}" aria-label="评估期平均覆盖度"></meter></div>
        </div><p class="brief-observation"><span>缺少配对盖度</span><strong>${figure(snap.missing_ha)} <small>ha</small></strong></p>` :
          '<p class="brief-missing">当前范围和时段缺少可发布的双期盖度结果。</p>'}
      </section>
      <section class="brief-read">
        <div class="brief-read-heading"><h2>光谱候选</h2><span>20 m</span></div>
        ${hasSpectral ? `<div class="brief-spectral">
          ${metric('共同有效面积', spectral.observed_ha, 'ha')}
          ${metric('增强候选', spectral.increase_candidate_ha, 'ha', 'tone-gain')}
          ${metric('减弱候选', spectral.decrease_candidate_ha, 'ha', 'tone-loss')}
        </div>` : '<p class="brief-missing">当前范围和时段没有匹配的光谱候选图。</p>'}
      </section>
    </aside>`;
  result.querySelector('[data-map-dates]').textContent = data.before.length && data.after.length
    ? data.before.join('、') + ' 至 ' + data.after.join('、') : '无可配对观测';
  return result;
}

export async function mountBrief(view, api, isCurrent, route) {
  view.innerHTML = `<div class="brief-shell"><div class="brief-intro"><div><h1>矿坑复绿评估简报</h1><p>双期盖度、光谱变化与现场证据</p></div>
    <div class="brief-links"><button data-page="field" disabled>现场植被观测</button><button data-page="remote" disabled>覆盖与精度</button><button data-page="inspection" disabled>斑块复核</button></div></div>
    <form class="brief-controls" aria-label="简报范围与时段"><label>参考分区<select name="zone_id" disabled></select></label><label>监测范围<select name="unit_id" disabled></select></label><label>基期与评估期<select name="period" disabled></select></label>
    <div class="brief-downloads"><a data-save download>下载简报 <span aria-hidden="true">↓</span></a><a data-json download>导出证据</a></div></form>
    <p data-brief-status role="status"></p><div data-body aria-busy="true"></div></div>`;
  const form = view.querySelector('form');
  const body = view.querySelector('[data-body]');
  const status = view.querySelector('[data-brief-status]');
  const links = [...view.querySelectorAll('.brief-links button')];
  const downloads = [...form.querySelectorAll('a')];
  let request = 0;
  let settings;
  let disposeMap = () => {};
  route.onDispose(() => disposeMap());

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
      remote: {...scope, pair_id:data.cover_pair_id ?? ''},
      inspection: {...scope, period_id:data.inspection_period_id ?? ''},
    };
    for (const button of links) {
      button.dataset.route = new URLSearchParams(destinations[button.dataset.page]);
      button.disabled = false;
    }
    for (const [index, action, suffix] of [[0, 'document', '简报.html'], [1, 'summary', '证据.json']]) {
      const link = downloads[index];
      link.href = '/api/pro/report/' + action + '?' + selected;
      link.download = file + '_绿化修复评估' + suffix;
    }
  }

  async function load(params, fallback = false) {
    const current = ++request;
    const query = new URLSearchParams(params);
    if (fallback) query.set('fallback_period', '1');
    body.setAttribute('aria-busy', 'true');
    disposeMap();
    body.replaceChildren();
    status.textContent = '正在核对来源及观测…';
    links.forEach(button => { button.disabled = true; });
    downloads.forEach(link => link.removeAttribute('href'));
    form.elements.unit_id.disabled = form.elements.period.disabled = true;
    try {
      const data = await api('/api/pro/report/preview?' + query);
      if (!isCurrent() || current !== request) return;
      const article = new DOMParser().parseFromString(data.html, 'text/html').querySelector('article');
      settings = data.settings;
      options('zone_id', data.zones.map(z => [z.id,z.name]), settings.zone_id);
      options('unit_id', [['','整个设计参考分区'], ...data.units.map(u => [u.id,u.name])], settings.unit_id || '');
      options('period', data.periods.length ? data.periods.map(p => [p.id, (p.label ? p.label+' · ' : '')+p.before.join('、')+' 至 '+p.after.join('、')+
        ' · '+[p.cover && '盖度', p.patches && '斑块'].filter(Boolean).join(' / ')]) : [['','无可配对观测']], settings.period || '');
      const selected = Object.fromEntries(Object.entries(settings).filter(([,value]) => value));
      route.saveRoute(selected);
      const zoneName = data.zones.find(z => z.id === settings.zone_id).name;
      const unitName = data.units.find(unit => unit.id === settings.unit_id)?.name;
      const periodLabel = data.periods.find(period => period.id === settings.period)?.label;
      const dates = [...data.before, ...data.after].sort();
      const file = [zoneName, unitName, periodLabel, dates.length ? dates[0] + '至' + dates.at(-1) : '无配对观测']
        .filter(Boolean).map(part => part.replace(/[<>:"/\\|?*]/g, '_').slice(0, 45)).join('_');
      bindLinks(data, new URLSearchParams(selected), file);
      const summary = dashboard(data);
      body.replaceChildren(summary, article);
      disposeMap = mountBriefMap(summary, data);
      status.textContent = params.period && params.period !== settings.period
        ? '新范围没有原时段，已显示可用的默认时段或观测空档。' : '';
    } catch (error) {
      if (!isCurrent() || current !== request) return;
      const retry = document.createElement('button');
      retry.type = 'button';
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
