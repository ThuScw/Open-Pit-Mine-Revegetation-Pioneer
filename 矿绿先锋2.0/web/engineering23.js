import {zonePicker,gridSwitch,drawGrids,drawZones} from './regions.js';
import {drawMineBasemap, mineBasemap} from './mine-basemap.js';

const endpoint = '/api/pro/field';
const h = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const n = (value, suffix = '') => value == null ? '—' : `${Number(value).toLocaleString('zh-CN',{maximumFractionDigits:3})}${suffix}`;
const o = (key,title) => `<option value="${h(key)}">${h(title)}</option>`;
const label = key => ({tree:'乔木',shrub:'灌木',herb:'草本',mine:'矿区样方',reference:'参照样方',field:'现场记录',
  policy:'规划依据',standard:'评估标准',design_reference:'公开设计参考',official_summary:'官方公开信息',historical_review:'历史资料',
  assessment_boundary:'已归档的边界资料',
  none:'未计数',standing:'本次植株计数',known_cohort:'同一批固定个体复查',spring:'春',summer:'夏',autumn:'秋',winter:'冬',
  layer:'该层整体',species:'指定物种',unclassified:'未分类',pure:'纯生',mixed:'混生',not_detected:'未检出目标种',
  fixed_plot_repeat:'固定样方复测',matched_reference:'同期参照',inside_reference:'落入参考图示',outside_reference:'参考图示外',
  unassigned:'未关联参考区',comparator:'参照样方',boundary_changed:'调查时边界',bundled:'公开资料原件',workspace:'现场归档',
  external:'官方原址',external_file:'外部原件'}[key] || key || '—');
const info = message => `<p class="eg-quiet">${h(message)}</p>`;
const section = (title,body,copy='') => `<section class="panel eg-panel"><header class="panel-head"><div><h2>${h(title)}</h2>${copy?info(copy):''}</div></header>${body}</section>`;
const table = (columns,rows,empty) => !rows.length ? `<div class="panel-body">${info(empty)}</div>` :
  `<div class="eg-scroll"><table><thead><tr>${columns.map(c=>`<th scope="col">${h(c)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const localLink = file => file.download_url?.startsWith(`${endpoint}/attachments/download?`) ?
  `<a href="${h(file.download_url)}" download="${h(`v${file.version}-${file.filename}`)}">${h(file.filename)} · v${file.version}</a>` :
  /^https:\/\//.test(file.external_url || '') ? `<a href="${h(file.external_url)}" rel="noopener" target="_blank">${h(file.filename)} ↗</a>` : h(file.filename);

function sourceText(data,id,version=null) {
  const row = data.sources.find(s=>s.id===id);
  if (!row) return h(id);
  const title = h(row.title);
  const source = /^https?:\/\//.test(row.url || '') ? `<a href="${h(row.url)}" target="_blank" rel="noopener">${title}</a>` : title;
  const files=row.attachments?.filter(file=>version==null||file.source_version===version) || [];
  return `${source}<br><small>${h(row.locator)}${version==null?'':` · 调查时版本 ${version}`}</small>${files.length ? `<br>${files.map(localLink).join('<br>')}` : ''}`;
}

const coords = geometry => geometry?.type==='Point' ? geometry.coordinates.map(value=>Number(value).toFixed(6)).join(', ') : '面状样方';

function mapField(canvas,data) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const pieces = g => !g ? [] : g.type==='Point' ? [[g.coordinates]] : g.type==='Polygon' ? g.coordinates : g.coordinates.flat();
  const zones = data.zones.filter(z=>!data.scope.zone_id || data.scope.zone_id===z.zone_id);
  const footprints = data.observations.length ? [...new Map(data.observations.map(row=>[`${row.plot_id}:${JSON.stringify(row.geometry)}`,row])).values()] : data.plots;
  const zonePieces = zones.flatMap(z=>pieces(z.geometry));
  const fieldPieces = footprints.flatMap(p=>pieces(p.geometry));
  const points = [...zonePieces,...fieldPieces].flat();
  ctx.fillStyle='#132425'; ctx.fillRect(0,0,canvas.width,canvas.height);
  if (!points.length) return;
  const [w,s,e,no] = points.reduce(([w,s,e,no],[x,y])=>[Math.min(w,x),Math.min(s,y),Math.max(e,x),Math.max(no,y)],[Infinity,Infinity,-Infinity,-Infinity]);
  const stretch=Math.cos((s+no)*Math.PI/360), scale=Math.min((canvas.width-80)/Math.max(.007,(e-w)*stretch),(canvas.height-50)/Math.max(.004,no-s));
  const point = ([x,y])=>[canvas.width/2+(x-(w+e)/2)*scale*stretch,canvas.height/2-(y-(s+no)/2)*scale];
  function path(rings) {
    ctx.beginPath();
    for(const ring of rings){
      if(ring.length===1){const [x,y]=point(ring[0]);ctx.moveTo(x+7,y);ctx.arc(x,y,7,0,2*Math.PI);continue;}
      ctx.moveTo(...point(ring[0]));for(const xy of ring.slice(1))ctx.lineTo(...point(xy));ctx.closePath();
    }
  }
  const image = new Image();
  function draw() {
    ctx.fillStyle='#101e2d';
    ctx.fillRect(0,0,canvas.width,canvas.height);
    if (image.naturalWidth) {
      drawMineBasemap(ctx, image, point);
      ctx.fillStyle='#06162655';
      ctx.fillRect(0,0,canvas.width,canvas.height);
      canvas.dataset.basemap = 'ready';
    }
    drawZones(ctx,point,data.scope.zone_id,1.4);
    drawGrids(ctx,point,1.65);
    for (const plot of footprints) {
      ctx.fillStyle=plot.role==='mine'?'#86e3b3':'#f6cd80';
      ctx.strokeStyle='#162630';
      ctx.lineWidth=2;
      path(pieces(plot.geometry));
      ctx.fill('evenodd');
      ctx.stroke();
    }
    // Place names beside the points, skipping labels that would obscure another site.
    const sites = footprints.filter(plot => plot.geometry?.type === 'Point').map(plot => ({
      xy: point(plot.geometry.coordinates), name: plot.plot_name || plot.name,
      color: plot.role === 'mine' ? '#86e3b3' : '#f6cd80',
    })).sort((a,b) => a.xy[0] - b.xy[0]);
    const boxes = sites.map(({xy:[x,y]}) => [x-10,y-10,x+10,y+10]);
    ctx.font='500 18px "Microsoft YaHei","Noto Sans CJK SC",sans-serif';
    for (const {xy:[x,y], name, color} of sites) {
      if (!name) continue;
      const width = ctx.measureText(name).width + 26;
      for (const [dx,dy] of [[-1,-1],[1,1],[1,-1],[-1,1]]) {
        const endX=x+dx*46, endY=y+dy*46;
        const left=dx<0 ? endX-width : endX, top=endY-19;
        const right=left+width, bottom=top+38;
        if (left<6 || top<6 || right>canvas.width-6 || bottom>canvas.height-6 ||
            boxes.some(([l,t,r,b])=>l<right && r>left && t<bottom && b>top)) continue;
        boxes.push([left,top,right,bottom]);
        ctx.beginPath();
        ctx.moveTo(x,y);
        ctx.lineTo(endX,endY);
        ctx.strokeStyle=color;
        ctx.lineWidth=1.6;
        ctx.stroke();
        ctx.fillStyle='#081d2eef';
        ctx.fillRect(left,top,width,38);
        ctx.strokeRect(left,top,width,38);
        ctx.fillStyle=color;
        ctx.fillText(name,left+13,top+25);
        break;
      }
    }
    ctx.fillStyle='#edf4ef';
    ctx.font='18px system-ui';
    ctx.fillText('↑ 北',canvas.width-58,26);
  }
  gridSwitch(canvas.previousElementSibling,draw);
  image.onload = () => { if (canvas.isConnected) draw(); };
  image.src = mineBasemap.url;
  draw();
}

export function mineFlora(vegetation,overview=false) {
  if(!vegetation?.names?.length)return '';
  const names=vegetation.names.map(name=>`<li>${h(name)}</li>`).join('');
  return `<aside class="mine-flora" aria-label="矿区主要树种">
    <strong><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M20 3C16 7 5 3 5 13a7 7 0 0 0 7 7c8 0 10-9 8-17Z"/><path d="M3 22c2-5 5-8 12-12"/></svg>矿区主要树种</strong>
    <ul>${names}</ul>${overview?'<a href="#field?tab=samples">现场观测 ↗</a>':''}
  </aside>`;
}

function observations(data) {
  const plots = data.plots;
  const samples = data.observations;
  const count = samples.filter(s=>s.role==='mine').length;
  const refs = samples.length-count;
  const top=`<div class="eg-top"><section class="panel"><div class="panel-head"><h2>${samples.length?'观测时的样方位置':'已登记样方位置'}</h2></div><canvas data-field-map class="eg-map" width="1100" height="480" aria-label="样方和参考区定位图">样方位置可在下方表格核对。</canvas><div class="eg-map-legend field-legend"><span>Sentinel-2 · ${mineBasemap.date}</span><span>工程地块</span><span>矿区样方</span><span>参照样方</span></div></section>
    ${section('现场调查汇总',`<div class="panel-body eg-counts"><div><small>样方</small><strong>${plots.length}</strong></div><div><small>矿区观测</small><strong>${count}</strong></div><div><small>参照观测</small><strong>${refs}</strong></div><div><small>存活情况待核实（次）</small><strong>${samples.filter(s=>s.unknown_count>0).length}</strong></div>${mineFlora(data.mine_vegetation)}</div>`)}</div>`;
  const add=`<div class="panel eg-bar"><span>现场样方观测</span>
    <button type="button" class="primary" data-field-tab="register">录入调查资料</button></div>`;
  if(!plots.length&&!samples.length)return top+add;
  return top+(samples.length?section('现场样方观测',table(['样方与日期','层次与对象','调查 / 样方面积（m²）','总体 / 目标 / 裸露盖度','调查 / 存活 / 死亡 / 未知','存活情况','原始记录'],samples.map(s=>[
      `${h(s.plot_name)}<br>${h(s.date)} · ${h(label(s.role))}<br><small>${h(coords(s.geometry))}<br>${h(s.stratum)}${s.unit_match_status==='boundary_changed'?' · 调查时边界':''}</small>`,
      `${h(label(s.layer))} · ${h(s.species)}<br><small>${h(label(s.scope))} · ${h(s.method)}</small>`,`${n(s.effective_area_m2)} / ${n(s.plot_area_m2)}`,
      `${n(s.cover_pct,'%')} / ${n(s.target_cover_pct,'%')} / ${n(s.bare_pct,'%')}`,[s.sampled_count,s.alive_count,s.dead_count,s.unknown_count].map(v=>n(v)).join(' / '),
      `${h(label(s.count_basis))}${s.count_basis==='known_cohort'?`<br>已核实植株成活率 ${n(s.survival_known_pct,'%')}<br>成活率范围 ${n(s.survival_lower_pct,'%')} 至 ${n(s.survival_upper_pct,'%')}<br><small>固定个体始于 ${h(s.cohort_start_date)}</small>`:s.count_basis==='standing'?`<br>已核实植株存活占比 ${n(s.known_alive_fraction_pct,'%')}`:''}`,
      `${sourceText(data,s.source_id,s.source_version)}<br><small>${h(s.observer)}${s.document_version?` · ${h(s.document_version)}`:''}</small>`
    ]))):add)+
    section('样方位置与面积',table(['样方名称/编号','角色与参考范围','点位或范围','样方面积','来源'],plots.map(p=>[
      `${h(p.name)}<br><small>${h(p.id)}</small>`,`${h(label(p.role))}<br><small>${h(label(p.zone_relation))}${p.location_note?` · ${h(p.location_note)}`:''}</small>`,
      `${h(coords(p.geometry))}<br><small>定位误差 ${n(p.location_error_m,' m')}</small>`,
      n(p.plot_area_m2,' m²'),sourceText(data,p.source_id)
    ]),'未登记样方'))+
    (data.comparisons.length?section('固定样方复测与同期参照',table(['对照方式','调查对象','调查日期','复测 / 参照日期','总盖度变化','目标盖度变化','裸露盖度变化'],data.comparisons.map(r=>[
      h(label(r.kind)),`${h(label(r.layer))} · ${h(r.species)}`,`${h(r.date)}<br><small>${h(r.plot_id)}</small>`,`${h(r.comparison_date)}<br><small>${h(r.comparison_plot_id)}</small>`,
      n(r.cover_delta_pp,' pp'),n(r.target_cover_delta_pp,' pp'),n(r.bare_delta_pp,' pp')
    ])),'同期参照 · 同组同季，调查日期相隔不超过 30 天'):'');
}

const templates = {
  sources:{id:'',title:'',issuer:'',date:'',document_version:'',locator:'',scope:'',url:null,notes:null},
  plots:{id:'',name:'',role:'mine',zone_id:null,unit_id:null,source_id:'',geometry:null,plot_area_m2:null,
    location_error_m:null,stratum:'',location_note:null,match_group:null},
  surveys:{id:'',plot_id:'',source_id:'',date:'',season:'summer',layer:'tree',scope:'layer',species:'',method:'',observer:'',
    effective_area_m2:null,cover_pct:null,target_cover_pct:null,bare_pct:null,canopy_continuity_pct:null,community_type:'unclassified',
    count_basis:'none',sampled_count:null,alive_count:null,dead_count:null,unknown_count:null,regeneration_count:null,
    cohort_start_date:null,cohort_label:null,cohort_source_id:null,phenology:null,notes:null}
};
const titles = {sources:'现场来源',plots:'样方位置',surveys:'现场调查'};
const fields = {id:'记录编号',title:'资料名称',issuer:'调查或记录单位',date:'调查日期',document_version:'文件版本',locator:'原表编号、页或照片名',scope:'调查对象与范围',
  url:'资料链接',notes:'现场说明',name:'样方名称',role:'样方角色',zone_id:'参考分区（可选）',unit_id:'已有空间边界（可选）',source_id:'调查资料来源',
  geometry:'WGS84 GeoJSON 点或面',plot_area_m2:'样方面积 m²',location_error_m:'定位误差 m',stratum:'坡位、底材或群落分层',
  location_note:'位置及参考区归属依据',match_group:'同期参照匹配组',plot_id:'调查样方',season:'季节',layer:'植被层次',species:'物种或群落对象',
  method:'现场方法',observer:'调查人或调查单位',effective_area_m2:'有效调查面积 m²',cover_pct:'同层总盖度 %',target_cover_pct:'目标盖度 %',
  bare_pct:'裸露盖度 %',canopy_continuity_pct:'乔木林冠连续性 %',community_type:'组成记录',count_basis:'植株计数方式',sampled_count:'抽查个体数',
  alive_count:'存活个体数',dead_count:'死亡个体数',unknown_count:'无法判定个体数',regeneration_count:'更新个体数',
  cohort_start_date:'固定个体起始记录日期',cohort_label:'固定个体清单、标签或编号',cohort_source_id:'固定个体起始来源',phenology:'物候和观测条件'};

function selectedOptions(category,key,data) {
  if (key==='zone_id') return data.zones.map(z=>[z.zone_id,z.name]);
  if (key==='unit_id') return data.units.map(u=>[u.id,u.name]);
  if (key==='source_id' || key==='cohort_source_id') return data.records.sources.filter(s=>s.kind==='field').map(s=>[s.id,s.title]);
  if (key==='plot_id') return data.records.plots.map(p=>[p.id,p.name]);
  if (key==='scope' && category!=='surveys') return null;
  const items = {role:['mine','reference'],season:['spring','summer','autumn','winter'],layer:['tree','shrub','herb'],
    scope:['layer','species'],community_type:['unclassified','pure','mixed','not_detected'],count_basis:['none','standing','known_cohort']}[key];
  return items?.map(value=>[value,label(value)]);
}

function typeOf(key) {
  if (key==='geometry') return 'json';
  if (key==='date' || key.endsWith('_date')) return 'date';
  if (['m2','pct','count','m'].some(suffix=>key.endsWith('_'+suffix))) return 'number';
  return 'text';
}

function download(payload,name) {
  const data = payload instanceof Blob ? payload : new Blob([JSON.stringify(payload,null,2)],{type:'application/json'});
  const url = URL.createObjectURL(data), anchor=document.createElement('a');
  anchor.href=url;anchor.download=name;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),300);
}

function registerView() {
  return section('登记现场调查',`<div class="panel-body eg-editor"><div class="eg-bar">
    <label>类别 <select data-field-category>${Object.entries(titles).map(([key,text])=>o(key,text)).join('')}</select></label>
    <label>选择记录 <select data-field-existing>${o('','新建')}</select></label></div><form data-field-form>
    <div class="eg-fields" data-field-fields></div><div class="eg-bar"><button type="submit" class="primary">保存</button><output data-field-feedback role="status"></output></div></form>
    <details class="eg-import"><summary>批量导入</summary><p>下载模板后填写资料来源、样方位置和现场调查。三类记录可以一并导入。</p>
      <label>选择 JSON 文件 <input type="file" accept=".json" data-field-import-file></label>
      <textarea aria-label="批量导入 JSON" data-field-import-body></textarea><div class="eg-bar"><button data-field-template type="button">下载所选类别模板</button>
      <button data-field-import type="button" class="primary">导入 JSON</button><output data-field-import-feedback role="status"></output></div></details></div>`,
    '先登记资料来源和样方位置，再选择样方录入调查结果。');
}

function bindRegister(view,api,recordData,state,refresh,current,vegetation) {
  const form=view.querySelector('[data-field-form]'), draft=view.querySelector('[data-field-fields]');
  const category=view.querySelector('[data-field-category]'), existing=view.querySelector('[data-field-existing]');
  const feedback=view.querySelector('[data-field-feedback]'), importFeedback=view.querySelector('[data-field-import-feedback]');
  const textarea=view.querySelector('[data-field-import-body]');
  category.value=state.category;
  function show() {
    const rows=recordData.records[category.value].filter(r=>r.version!=null&&!r.legacy&&(category.value!=='sources'||r.kind==='field'));
    const prior=rows.find(row=>row.id===existing.value);
    existing.innerHTML=o('','新建')+rows.map(r=>o(r.id,`${r.name||r.title||r.id} · v${r.version}`)).join('');
    existing.value=prior?.id||'';
    draft.innerHTML=Object.entries(templates[category.value]).map(([key,placeholder])=>{
      const value=prior?prior[key]:placeholder, choices=selectedOptions(category.value,key,recordData), type=typeOf(key);
      const caption=`<span>${h(fields[key])}</span>`;
      if (choices) return `<label>${caption}<select name="${key}">${o('','请选择或留空')}${choices.map(([a,b])=>o(a,b)).join('')}</select></label>`;
      if (type==='json') return `<label class="eg-wide">${caption}<textarea name="${key}" spellcheck="false" placeholder="可直接填写上方经纬度，或在此粘贴 WGS84 GeoJSON 点或面">${h(value==null||value.type==='Point'?'':JSON.stringify(value))}</textarea></label>`;
      return `<label>${caption}<input name="${key}" type="${type}" ${type==='number'?'step="any"':''} ${key==='id'&&prior?'readonly':''} value="${h(value)}"></label>`;
    }).join('');
    if (category.value==='surveys' && vegetation?.names?.length) {
      const species=form.elements.species;
      const shortcuts=vegetation.names.map(name=>`<button type="button" data-species="${h(name)}">${h(name)}</button>`).join('');
      species.placeholder='选择下方树种或输入其他名称';
      species.closest('label').insertAdjacentHTML('afterend',
        `<div class="eg-wide species-choices" role="group" aria-label="矿区树种快选"><span>矿区树种快选</span>${shortcuts}</div>`);
      const buttons=draft.querySelectorAll('[data-species]');
      const highlight=()=>buttons.forEach(button=>button.setAttribute('aria-pressed',
        String(form.elements.scope.value==='species'&&button.dataset.species===species.value.trim())));
      buttons.forEach(button=>button.onclick=()=>{
        species.value=button.dataset.species;
        form.elements.scope.value='species';
        highlight();
      });
      species.oninput=form.elements.scope.onchange=highlight;
    }
    if (category.value==='plots') {
      const lng=prior?.geometry?.type==='Point'?prior.geometry.coordinates[0]:'';
      const lat=prior?.geometry?.type==='Point'?prior.geometry.coordinates[1]:'';
      const coordinates=`<label><span>经度（定位点）</span><input name="longitude" type="number" step="any" value="${h(lng)}"></label><label><span>纬度（定位点）</span><input name="latitude" type="number" step="any" value="${h(lat)}"></label>`;
      draft.querySelector('[name="geometry"]').parentElement.insertAdjacentHTML('beforebegin',coordinates);
    }
    for (const select of draft.querySelectorAll('select')) select.value=(prior?prior[select.name]:templates[category.value][select.name])||'';
    if(category.value==='plots')zonePicker(form.elements.zone_id,{optional:true});
    if(category.value==='surveys'){
      // The surveyor chooses the observed layer independently of the common name.
      if(!prior)form.elements.layer.value='';
      form.elements.layer.required=true;
      form.elements.layer.options[0].textContent='请选择植被层次';
      form.elements.species.oninput?.();
    }
  }
  show();
  category.onchange=()=>{state.category=category.value;existing.value='';show();};
  existing.onchange=show;
  form.onsubmit=async event=>{
    event.preventDefault();const button=form.querySelector('button[type="submit"]');button.disabled=true;
    try{
      const values=new FormData(form), type=category.value;
      const row=Object.fromEntries(Object.keys(templates[type]).map(key=>{
        const text=String(values.get(key)||'').trim();
        return [key,!text?null:typeOf(key)==='json'?JSON.parse(text):typeOf(key)==='number'?Number(text):text];
      }));
      if(type==='plots'&&!row.geometry){
        const longitude=values.get('longitude'),latitude=values.get('latitude');
        if(longitude!==''&&latitude!=='') row.geometry={type:'Point',coordinates:[Number(longitude),Number(latitude)]};
      }
      const prior=recordData.records[type].find(r=>r.id===existing.value);
      if(prior)row.version=prior.version;
      await api(`${endpoint}/${type}`,row);
      if(current())await refresh('调查记录已保存。');
    }catch(error){if(current())feedback.textContent=error.message;}
    finally{button.disabled=false;}
  };
  view.querySelector('[data-field-import-file]').onchange=async event=>{
    try{const file=event.target.files[0];if(file)textarea.value=await file.text();}
    catch(error){if(current())importFeedback.textContent=error.message;}
  };
  view.querySelector('[data-field-template]').onclick=()=>download({mode:recordData.mode,records:{[category.value]:[templates[category.value]]}},`复绿观测-${titles[category.value]}.json`);
  view.querySelector('[data-field-import]').onclick=async event=>{
    const button=event.currentTarget;button.disabled=true;
    try{const saved=await api(`${endpoint}/import`,JSON.parse(textarea.value.replace(/^\uFEFF/,'')));
      if(current())await refresh(`已导入 ${saved.count} 条记录。`);
    }catch(error){if(current())importFeedback.textContent=error.message;}
    finally{button.disabled=false;}
  };
}

function referencesView(data,state) {
  const items=data.attachments.filter(a=>!state.source||a.source_id===state.source);
  const known=data.sources.find(s=>s.id===state.source);
  const allowed=known?.kind==='field';
  return section('原件与出处',`<div class="panel-body"><div class="eg-bar"><label>来源 <select data-field-source>${o('','所有现场与公开来源')}${data.sources.map(s=>o(s.id,s.title)).join('')}</select></label>
    <button data-field-verify ${items.length?'':'disabled'} type="button">校验归档</button><button data-field-backup ${items.some(a=>['workspace','bundled'].includes(a.delivery))?'':'disabled'} type="button">备份原件</button></div>
    <form class="eg-bar" data-field-file-form><label>现场照片、原表或坐标文件 <input name="file" type="file" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.webp,.geojson,.json,.csv,.txt,.docx,.xlsx" required ${allowed?'':'disabled'}></label>
    <button class="primary" ${allowed?'':'disabled'}>归档现场原件</button></form><output data-field-file-feedback role="status"></output></div>`,
    '选择资料来源后上传原件。每个文件最大 10 MiB，同名文件保留历史版本。')+
    section('已归档的调查资料',table(['来源','文件版本','保存方式','归档时间'],items.map(a=>[
      h(data.sources.find(s=>s.id===a.source_id)?.title||a.source_id),localLink(a),h(label(a.delivery)),h(a.uploaded_at||a.fingerprinted_at||'—')
    ]),'暂无归档文件。'))+section('现场与公开来源',table(['名称和定位','来源类别','适用信息'],data.sources.filter(s=>!state.source||s.id===state.source).map(s=>[
      sourceText(data,s.id),h(label(s.evidence_role||s.kind)),`${h(s.issuer)}<br>${h(s.scope)}`
    ]),'暂无来源记录。'));
}

function bindReferences(view,api,data,state,refresh,current) {
  const select=view.querySelector('[data-field-source]'), feedback=view.querySelector('[data-field-file-feedback]');
  if(data.sources.some(s=>s.id===state.source))select.value=state.source;
  select.onchange=()=>{state.source=select.value;refresh();};
  const path=action=>`${endpoint}/attachments/${action}?${new URLSearchParams(state.source?{source_id:state.source}:{})}`;
  async function perform(button,action){button.disabled=true;feedback.textContent='正在处理…';
    try{await action();}catch(error){if(current())feedback.textContent=error.message;}finally{button.disabled=false;}}
  view.querySelector('[data-field-file-form]').onsubmit=event=>{
    event.preventDefault();const form=event.currentTarget,source=state.source,file=form.elements.file.files[0];
    perform(form.querySelector('button'),async()=>{
      if(!source||!file?.size||file.size>10*1024*1024)throw Error('请选择现场来源和10 MiB内的非空文件');
      const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',',2)[1]);
        reader.onerror=()=>reject(reader.error||Error('无法读取所选文件'));reader.readAsDataURL(file);});
      const result=await api(`${endpoint}/attachments`,{source_id:source,filename:file.name,data_base64:encoded,mode:data.mode});
      if(current())await refresh(result.added?'已归档现场原件。':'相同附件版本已归档。');
    });
  };
  view.querySelector('[data-field-verify]').onclick=event=>perform(event.currentTarget,async()=>{
    const result=await api(path('verify'));
    const portable=result.attachments.filter(a=>['external_reference','external_file'].includes(a.status)).length;
    if(current())feedback.textContent=`已校验通过 ${result.verified} / ${result.count-portable} 件本地原件。${portable?`另有 ${portable} 件外部原件待另行复核。`:''}`;
  });
  view.querySelector('[data-field-backup]').onclick=event=>perform(event.currentTarget,async()=>{
    const response=await fetch(path('backup'));
    if(!response.ok)throw Error((await response.json()).error||'备份未完成');
    const blob=await response.blob();if(current()){download(blob,'复绿观测原件备份.zip');feedback.textContent='原件和核对清单已备份。';}
  });
}

export async function mountFieldObservations(view,api,isCurrent,route) {
  if(!document.querySelector('link[href="/engineering23.css"]')){
    const style=document.createElement('link');style.rel='stylesheet';style.href='/engineering23.css';document.head.append(style);
  }
  const start = key => route.params.get(key) || '';
  const state={tab:['register','references'].includes(start('tab')) ? start('tab') : 'samples',category:'sources',
    zone:start('zone_id'),unit:start('unit_id'),plot:start('plot_id'),after:start('from_date'),before:start('to_date'),source:'',request:0};
  let registeredPlots=[];
  view.innerHTML=info('正在读取复绿观测…');
  async function refresh(message='') {
    const request=++state.request, current=()=>isCurrent()&&state.request===request;
    try{
      const query=new URLSearchParams();
      for(const [name,value] of [['zone_id',state.zone],['unit_id',state.unit],['plot_id',state.plot],['from_date',state.after],['to_date',state.before]])if(value)query.set(name,value);
      const [data,editable]=await Promise.all([api(`${endpoint}/summary?${query}`),state.tab==='register'?api(`${endpoint}/records`):null]);
      if(!current())return;
      route.saveRoute(Object.fromEntries([...query, ['tab',state.tab]]));
      if(!state.plot || !registeredPlots.some(row=>row.id===state.plot))registeredPlots=data.plots;
      const tabs={samples:'样方与观测',register:'录入与导入',references:'原件与出处'};
      const selector=state.tab==='samples'?`<form data-field-filters class="eg-bar" aria-label="筛选复绿现场观测">
        <label>参考分区 <select name="zone">${o('','全部参考分区')}${data.zones.map(z=>o(z.zone_id,z.name)).join('')}</select></label>
        <label>监测范围 <select name="unit">${o('','全部监测范围')}${data.units.filter(u=>u.geometry).map(u=>o(u.id,u.name)).join('')}</select></label>
        <label>样方 <select name="plot">${o('','全部样方')}${registeredPlots.map(p=>o(p.id,p.name)).join('')}</select></label>
        <label>起始日期 <input type="date" name="after" value="${h(state.after)}"></label>
        <label>截止日期 <input type="date" name="before" value="${h(state.before)}"></label><button>应用筛选</button><output data-field-filter-status role="status"></output></form>`:'';
      view.innerHTML=`<div class="engineering23" data-field-observations><header class="page-heading"><div><h1>复绿现场观测</h1></div><div class="heading-actions">
        ${data.mode==='demo'?'<span class="tag">演示工作区 · 模拟样方</span>':''}<button type="button" data-field-export>导出调查记录</button></div></header>
        <div class="eg-tabs">${Object.entries(tabs).map(([key,title])=>`<button type="button" data-field-tab="${key}" aria-pressed="${state.tab===key}">${h(title)}</button>`).join('')}</div>
        ${selector}${message?`<p class="eg-feedback" role="status">${h(message)}</p>`:''}<div class="eg-content">${state.tab==='samples'?observations(data):state.tab==='register'?registerView():referencesView(data,state)}</div></div>`;
      for(const button of view.querySelectorAll('[data-field-tab]'))button.onclick=()=>{state.tab=button.dataset.fieldTab;refresh();};
      view.querySelector('[data-field-export]').onclick=()=>download(data,`矿绿先锋-${data.mode==='demo'?'演示-':''}复绿现场观测.json`);
      if(state.tab==='samples'){
        const form=view.querySelector('[data-field-filters]');
        for(const key of ['zone','unit','plot'])form.elements[key].value=state[key];
        zonePicker(form.elements.zone);
        form.elements.zone.onchange=()=>{
          form.elements.unit.replaceChildren(new Option('全部监测范围',''));
          form.elements.plot.replaceChildren(new Option('全部样方',''));
        };
        form.elements.unit.onchange=()=>{form.elements.plot.value='';};
        form.onsubmit=event=>{
          event.preventDefault();
          if(form.elements.after.value && form.elements.before.value && form.elements.before.value<form.elements.after.value){
            form.querySelector('[data-field-filter-status]').textContent='截止日期不能早于起始日期。';
            return;
          }
          for(const key of ['zone','unit','plot','after','before'])state[key]=form.elements[key].value;
          refresh();
        };
        mapField(view.querySelector('[data-field-map]'),data);
      }else if(state.tab==='register')bindRegister(view,api,editable,state,refresh,current,data.mine_vegetation);
      else bindReferences(view,api,data,state,refresh,current);
    }catch(error){if(current()){view.innerHTML=`<div class="panel panel-body"><p role="alert">${h(error.message)}</p><button type="button" data-field-retry>重新加载</button></div>`;
      view.querySelector('[data-field-retry]').onclick=()=>refresh();}}
  }
  await refresh();
}

export const mountEngineering = mountFieldObservations;

