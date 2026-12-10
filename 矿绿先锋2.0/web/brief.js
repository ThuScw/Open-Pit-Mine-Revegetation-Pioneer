export async function mountBrief(view, api, isCurrent, route) {
  view.innerHTML = `<div class="brief-shell"><div class="brief-intro"><div><h1>矿坑复绿评估简报</h1><p>查看各分区的植被覆盖变化、持续性和现场证据，核对观测面积与误差。</p></div>
    <div class="brief-links"><button data-page="field" disabled>现场植被观测</button><button data-page="remote" disabled>覆盖与精度</button><button data-page="inspection" disabled>斑块复核</button></div></div>
    <form class="brief-controls"><label>参考分区<select name="zone_id" disabled></select></label><label>监测范围<select name="unit_id" disabled></select></label><label>基期与评估期<select name="period" disabled></select></label>
    <a data-save download>下载离线简报</a><a data-json download>导出证据</a></form>
    <p data-brief-status role="status"></p><div data-body aria-busy="true"></div></div>`;
  const form = view.querySelector('form');
  const body = view.querySelector('[data-body]');
  const status = view.querySelector('[data-brief-status]');
  const links = [...view.querySelectorAll('.brief-links button')];
  const downloads = [...form.querySelectorAll('a')];
  let request = 0;
  let settings;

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
      body.replaceChildren(article);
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
