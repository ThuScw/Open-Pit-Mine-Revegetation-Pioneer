export async function mountBrief(view, api, isCurrent) {
  view.innerHTML = `<div class="brief-shell"><div class="brief-intro"><div><h1>矿坑复绿评估简报</h1><p>查看各分区的植被覆盖变化、持续性和现场证据，核对观测面积与误差。</p></div>
    <div class="brief-links"><button data-page="field">现场植被观测</button><button data-page="remote">覆盖与精度</button><button data-page="inspection">斑块复核</button></div></div>
    <form class="brief-controls"><label>参考分区<select name="zone_id"></select></label><label>监测范围<select name="unit_id"></select></label><label>基期与评估期<select name="period"></select></label>
    <a data-save download="西露天矿绿化修复评估简报.html">下载离线简报</a><a data-json download="西露天矿绿化修复评估证据.json">导出证据</a></form>
    <div data-body aria-busy="true">正在核对来源及观测…</div></div>`;
  const form = view.querySelector('form');
  const body = view.querySelector('[data-body]');
  let request = 0;
  function options(name, items, selected) {
    const control = form.elements[name];
    control.replaceChildren(...items.map(([value, label]) => new Option(label, value, false, selected === value)));
    control.disabled = items.length < 2;
  }
  async function load(params) {
    const current = ++request;
    const query = new URLSearchParams(params).toString();
    body.setAttribute('aria-busy', 'true');
    form.querySelectorAll('a').forEach(a => a.removeAttribute('href'));
    try {
      const data = await api('/api/pro/report/preview?' + query);
      if (!isCurrent() || current !== request) return;
      options('zone_id', data.zones.map(z => [z.id,z.name]), data.settings.zone_id);
      options('unit_id', [['','整个设计参考分区'], ...data.units.map(u => [u.id,u.name])], data.settings.unit_id || '');
      options('period', data.periods.length ? data.periods.map(p => [p.id, (p.label ? p.label+' · ' : '')+p.before.join('、')+' 至 '+p.after.join('、')+
        ' · '+[p.cover && '盖度', p.patches && '斑块'].filter(Boolean).join(' / ')]) : [['','无可配对观测']], data.settings.period || '');
      const selected = new URLSearchParams(Object.entries(data.settings).filter(([,v]) => v));
      const file = data.zones.find(z => z.id === data.settings.zone_id).name;
      const save = form.querySelector('[data-save]');
      save.href = '/api/pro/report/document?' + selected;
      save.download = file + '_绿化修复评估简报.html';
      const evidence = form.querySelector('[data-json]');
      evidence.href = '/api/pro/report/summary?' + selected;
      evidence.download = file + '_绿化修复评估证据.json';
      body.replaceChildren(new DOMParser().parseFromString(data.html, 'text/html').querySelector('article'));
    } catch (error) {
      if (isCurrent() && current === request) body.textContent = '简报读取失败。' + error.message;
    } finally {
      if (isCurrent() && current === request) body.setAttribute('aria-busy', 'false');
    }
  }
  form.onchange = event => {
    const params = {zone_id: form.elements.zone_id.value};
    if (event.target.name !== 'zone_id' && form.elements.unit_id.value) params.unit_id = form.elements.unit_id.value;
    if (event.target.name === 'period' && form.elements.period.value) params.period = form.elements.period.value;
    load(params);
  };
  await load({});
}
