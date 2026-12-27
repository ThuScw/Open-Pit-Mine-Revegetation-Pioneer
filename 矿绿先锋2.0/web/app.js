import {NO_ZONES,loadRegions, regions, siteById, overviewSelector, mountOverview, updateGrids} from './regions.js';
import {timeline as imageTimeline,mountTimeline,defaultPhoto} from './image-history.js';
import {mineBasemap, mineImagePoint} from './mine-basemap.js';
import {mountTerrain} from './terrain.js';
import {greeningView, mountGreening, discoveryView, mountDiscovery} from './greening.js?v=20261205';
const $=s=>document.querySelector(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=(v,n=3)=>v==null?'—':Number(v).toFixed(n),pct=v=>v==null?'待采集':(v*100).toFixed(1)+'%';
import {mountWestMine} from './xilutian.js?v=21';
import {mountBrief} from './brief.js';
import {mountFieldObservations, mineFlora} from './engineering23.js';
import {mountRemote} from './remote23.js';
import {mountInspection} from './inspection23.js';
const professionalViews = {brief: mountBrief, field: mountFieldObservations, remote: mountRemote, inspection: mountInspection};
const titles={brief:'矿坑复绿评估简报',field:'现场植被观测',remote:'覆盖与精度',inspection:'斑块复核',xilutian:'西露天矿分区评估',overview:'运行总览',assessment:'恢复评价',greening:'绿化评估',plots:'监测地块',data:'数据来源'};
const statusNames={tracking:'持续跟踪',seasonal:'物候跟踪',check:'待现场核查',supplement:'待补观测'};
const conclusions={normal:'长势正常',issue:'发现问题',review:'继续复核'};
let overviewPhoto = defaultPhoto;
const timelineSession = {};
let state,token,selected='G1',terrain,page='overview',saving=false,loadSeq=0,pollTimer,renderSeq=0,terrainMode='3d',terrainStyle='satellite',exaggeration=2.5;
const today=()=>new Date().toLocaleDateString('sv-SE');
function toast(s){$('#toast').textContent=s;$('#toast').classList.add('show');clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('#toast').classList.remove('show'),3500)}
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Ecology-Token':token},body:JSON.stringify(body)}:{});const v=await r.json();if(!r.ok)throw Error(v.error||'请求未完成，请重试');return v}
function badge(s){return `<span class="badge ${esc(s)}">${esc(statusNames[s]||s)}</span>`}
function heading(k,title,desc,actions=''){return `<div class="page-heading"><h1>${title}</h1><div class="heading-actions">${actions}</div></div>`}
function engineeringList(){
  const rows=regions.sites.map(s=>`<tr data-engineering-id="${s.id}"><td>${esc(s.main)}</td><td><a href="#xilutian?zone_id=${s.id}">${esc(s.name)}</a></td><td>${s.area.toFixed(4)}</td><td>${s.eligible?'核心区评估':'局部观测'}</td><td><a href="#brief?zone_id=${s.id}">查看简报 ↗</a></td></tr>`).join('');
  return `<section class="panel section-gap engineering-list"><div class="panel-head"><h2>修复工程地块</h2><span class="muted">5 个主区 · 8 个地块</span></div>${overviewSelector()}<div class="table-wrap"><table><thead><tr><th>主区</th><th>工程地块</th><th>设计面积（公顷）</th><th>遥感评估</th><th>简报</th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
}
async function showRegionReadout(box,id) {
  const site=siteById(id);
  box.dataset.zone=id;
  box.hidden=!site;
  if(!site)return;
  box.textContent='正在读取工程地块评估…';
  try{
    const data=await api('/api/pro/report/preview?zone_id='+encodeURIComponent(id));
    if(!box.isConnected || box.dataset.zone!==id)return;
    if(data.local){
      const m=data.local.comparison;
      box.textContent=[site.name,data.local.label,m.label,'样本盖度 '+fmt(m.before_pct,2)+'% → '+fmt(m.after_pct,2)+'%　·　'+m.n+' 个配对像元',data.local.sensitivity].join('　·　');
      return;
    }
    const snap=data.snap;
    const summary=snap?.common_ha>0 && Number.isFinite(snap.delta?.mean)
      ?'植被盖度 '+fmt(snap.before.mean,2)+'% → '+fmt(snap.after.mean,2)+'%　·　共同观测 '+fmt(snap.common_ha,2)+' 公顷'
      :'暂无同期盖度对照';
    box.textContent=[site.name,[data.before[0],data.after.at(-1)].filter(Boolean).join(' 至 '),summary].filter(Boolean).join('　·　');
  }catch{
    if(box.dataset.zone===id)box.textContent='地块评估读取失败，请刷新重试。';
  }
}
function selectPlot(){return `<select class="plot-select" aria-label="历史网格或登记地块" data-select="plot">${state.plots.map(p=>`<option value="${esc(p.id)}" ${p.id===selected?'selected':''}>${esc(p.id)} · ${esc(p.name)}</option>`).join('')}</select>`}
function pair(k,v){return `<div><dt>${k}</dt><dd>${v}</dd></div>`}
function greenComparison(a) {
  if (!a.latest) return '选择有卫星观测的地块查看绿度变化。';
  const latest = a.latest.date + ' 的植被指数（NDVI）为 ' + fmt(a.latest.ndvi);
  if (!Number.isFinite(a.delta)) return latest + '。';
  const diff = Math.abs(a.delta);
  return latest + (diff < 0.0005 ? '，与历史同期持平。' :
    '，比历史同期' + (a.delta > 0 ? '高 ' : '低 ') + fmt(diff) + '。');
}
function metrics(a){return `<dl class="meta-list">${pair('最近有效影像',esc(a.latest?.date||'待补采'))}${pair('历史同期 NDVI',fmt(a.baseline))}${pair('与同期相比',a.delta==null?'—':(a.delta>=0?'+':'')+fmt(a.delta))}${pair('有效陆地占比',a.latest?pct(a.latest.land_valid_fraction):'—')}${pair('累计有效观测',a.valid_count+' 次')}</dl>`}
function trend(a,height=240){const pts=a.series;if(!pts.length)return '<div class="empty"><strong>暂无有效观测</strong></div>';const w=750,h=height,l=45,r=18,t=18,b=35,minT=Date.parse(pts[0].date),maxT=Date.parse(pts.at(-1).date);const x=d=>l+(Date.parse(d)-minT)/(maxT-minT||1)*(w-l-r),y=v=>t+(1-v)/1.2*(h-t-b);let svg='';for(const v of [0,.2,.4,.6,.8,1])svg+=`<line x1="${l}" y1="${y(v)}" x2="${w-r}" y2="${y(v)}"/><text x="5" y="${y(v)+4}">${v.toFixed(1)}</text>`;if(a.baseline!=null)svg+=`<line class="baseline" x1="${l}" y1="${y(a.baseline)}" x2="${w-r}" y2="${y(a.baseline)}"/>`;svg+=`<path class="trace" d="${pts.map((p,i)=>(i?'L':'M')+x(p.date)+','+y(p.ndvi)).join(' ')}"/>`;svg+=pts.map(p=>`<circle cx="${x(p.date)}" cy="${y(p.ndvi)}" r="3.5"><title>${esc(p.date)} | NDVI ${fmt(p.ndvi)} | 有效陆地 ${pct(p.land_valid_fraction)}</title></circle>`).join('');for(const i of [...new Set([0,Math.floor(pts.length/2),pts.length-1])])svg+=`<text x="${x(pts[i].date)}" y="${h-7}" text-anchor="${i===0?'start':i===pts.length-1?'end':'middle'}">${esc(pts[i].date)}</text>`;return `<svg class="chart" role="img" aria-label="${esc(a.name)}的NDVI历史观测曲线" viewBox="0 0 ${w} ${h}">${svg}</svg>`}
function focusCard(a){return `<div class="panel"><div class="panel-head"><h2>当前观测</h2>${badge(a.status)}</div><div class="panel-body"><div class="focus-title"><h3>${esc(a.name)}</h3><span class="muted">${esc(a.plot_id)}</span></div><div class="ndvi-number">${fmt(a.latest?.ndvi)}<small>NDVI</small></div>${metrics(a)}<div class="reason">${esc(a.reason)}</div><div class="focus-actions"><button class="primary" data-page="inspection">查看斑块复核</button><button data-page="data">检索卫星影像</button></div><p class="section-note">评价日期 ${esc(a.as_of)}</p></div></div>`}
function assessmentRows(){return state.assessments.map(a=>`<tr><td><span class="cell-name">${esc(a.name)}<small>${esc(a.plot_id)} · ${state.plots.find(p=>p.id===a.plot_id).kind==='reference'?'历史观测区':'监测地块'}</small></span></td><td>${esc(a.latest?.date||'待补采')}</td><td>${fmt(a.latest?.ndvi)}</td><td>${fmt(a.baseline)}</td><td>${badge(a.status)}</td><td><button class="link-button" data-action="inspect" data-id="${esc(a.plot_id)}">恢复评价 ↗</button></td></tr>`).join('')}
function overview(){
  const a=state.assessments.find(a=>a.plot_id===selected)||state.assessments[0],real=state.plots.filter(p=>p.kind==='restoration').length,scenes=Array.isArray(state.scenes)?state.scenes:state.scenes.scenes||[],valid=state.assessments.reduce((n,a)=>n+a.valid_count,0);
  const panel=(title,body,action='')=>`<div class="panel"><div class="panel-head"><h2>${title}</h2>${action}</div>${body}</div>`;
  const counts=state.census.sources.s2;
  const years=Object.entries(state.census.annual_counts).map(([year,totals])=>[year,totals.s2]);
  const max=Math.max(...years.map(([,v])=>v.passes),1);
  const source=panel('历年卫星观测',`<div class="cc-data-pair"><div><strong>${counts.downloaded}</strong><span>已取得（景）</span></div><div><strong>${counts.usable}</strong><span>有效影像（景）</span></div></div>
    <div class="cc-bars" role="img" aria-label="各年度 Sentinel-2 影像 ${years.map(([year,v])=>year+' 年 '+v.downloaded+' 景，有效 '+v.usable+' 景').join('，')}">
      ${years.map(([year,v])=>`<div title="${year} 年 · 过境 ${v.passes} 次 · 已取得 ${v.downloaded} 景 · 有效 ${v.usable} 景 · 缺失 ${v.missing} 景">
      <b>${v.downloaded}</b><i style="height:${Math.max(8,v.downloaded/max*76)}px;--usable:${100*v.usable/(v.downloaded||1)}%"></i><span>${year}</span></div>`).join('')}</div>
    <div class="cc-footnote"><span class="scene-key">Sentinel-2 · 已取得 / 有效</span></div>`,
    `<a class="text-button" href="#remote?ledger=1">逐年明细 ↗</a>`);
  const grids=panel('观测网格与登记地块',`<div class="cc-table-head"><span>编号</span><span>最近 NDVI</span><span>评价状态</span></div>${state.assessments.map(r=>`<button class="cc-grid-row ${r.plot_id===selected?'selected':''}" data-cell="${esc(r.plot_id)}"><span><i class="cc-dot ${r.status==='tracking'?'good':'cyan'}"></i>${esc(r.plot_id)}</span><b>${fmt(r.latest?.ndvi)}</b><small>${esc(statusNames[r.status])}</small></button>`).join('')}<div class="cc-footnote">评价日期 ${esc(state.as_of)} · ${state.plots.length} 个地块</div>`);
  const engines=panel('植被指数预测周期',(state.models.engines||[]).map(e=>`<button class="cc-engine" data-page="data"><span><i class="cc-dot cyan"></i>${esc(e.name)}</span><b>${e.horizon_days}<small> 天</small></b></button>`).join(''));
  const spatial=panel('矿区空间视图',`${overviewSelector()}<div class="terrain-wrap">${terrainMode==='3d'?'<canvas id="terrain" tabindex="0" aria-label="可旋转的西露天矿三维地形"></canvas><div class="map-labels" id="terrain-labels"></div>':`<div class="zone-satellite"><img class="map-fallback" src="${overviewPhoto.url}" alt="西露天矿卫星平面图"><canvas class="zone-plan" width="1376" height="684" aria-label="工程地块边界"></canvas></div>`}<div class="sat-caption" aria-hidden="true" hidden><time></time><span></span></div><div class="terrain-top"><strong>抚顺 · 西露天矿</strong><p>123.8721° E / 41.8446° N</p></div><div class="north"><b>↑</b>N</div>${terrainMode==='3d'?`<div class="terrain-look"><button data-terrain-style="technical" class="${terrainStyle==='technical'?'active':''}">地形起伏</button><button data-terrain-style="satellite" class="${terrainStyle==='satellite'?'active':''}">卫星影像</button></div>`:''}</div><div class="zone-map-key" aria-label="工程范围图例"><span>核心区评估</span><span>局部观测</span><span>所选地块</span></div>${imageTimeline(overviewPhoto)}<div class="terrain-tools"><button data-action="map-reset" ${terrainMode==='2d'?'disabled':''}>重置视角</button><button data-action="map-top" ${terrainMode==='2d'?'disabled':''}>俯视</button><button data-action="map-in" aria-label="放大地形" ${terrainMode==='2d'?'disabled':''}>＋</button><button data-action="map-out" aria-label="缩小地形" ${terrainMode==='2d'?'disabled':''}>−</button><button data-page="data">图层数据 ↗</button><label>垂直比例 <input id="exaggeration" type="range" min="1" max="5" step=".5" value="${exaggeration}" aria-label="垂直比例" ${terrainMode==='2d'?'disabled':''}><output id="exaggeration-label">${exaggeration.toFixed(1)}×</output></label></div>${mineFlora(state.mine_vegetation,true)}${terrainUnavailable?'<p role="status">当前显示卫星平面图。</p>':''}`,`<div class="segmented"><button data-mapmode="3d" class="${terrainMode==='3d'?'active':''}" ${terrainUnavailable?'disabled':''}>3D 地形</button><button data-mapmode="2d" class="${terrainMode==='2d'?'active':''}">卫星平面</button></div>`);
  const sourceType=state.plots.find(p=>p.id===selected).kind==='reference'?'历史网格':'登记地块';
  const curve=panel(`${sourceType} ${esc(selected)} · 植被变化`,`<div class="cc-trend-body">${trend(a,180)}<div class="legend"><span>历史观测</span><span class="baseline-key">历史同期</span></div></div>`,`<button class="text-button" data-page="assessment">恢复评价 ↗</button>`);
  const current=panel(`${sourceType} ${esc(selected)} · 恢复评价`,`<div class="cc-prediction"><span>${esc(a.name)}</span><strong>${fmt(a.latest?.ndvi)}</strong><small>最近有效 NDVI</small></div><div class="cc-evaluation"><dl class="meta-list">${pair('观测日期',esc(a.latest?.date||'待补采'))}${pair('历史同期',fmt(a.baseline))}${pair('较同期变化',a.delta==null?'—':(a.delta>=0?'+':'')+fmt(a.delta))}${pair('评价状态',badge(a.status))}</dl></div><button class="cc-open" data-action="inspect" data-id="${esc(selected)}">查看恢复评价 <span>↗</span></button><button class="cc-open" data-page="greening">查看盖度变化 <span>↗</span></button>`);
  const archive=panel('监测地块',`<div class="cc-layers"><div><span>登记地块</span><b>${real} 个</b></div><div><span>历史观测网格</span><b>${state.plots.filter(p=>p.kind==='reference').length} 个</b></div><div><span>地块现场观测</span><b>${state.records.length} 条</b></div></div>`,`<button class="text-button" data-page="plots">查看边界 ↗</button>`);
  return `<div class="cc-summary"><div class="cc-summary-title"><span class="cc-live"><i></i>运行总览</span><h1>抚顺西露天矿</h1><small>植被监测与地块复查</small></div>${[['Sentinel-2 过境',counts.passes,'次'],['工程地块',regions.sites.length,'个'],['有效观测记录',valid,'条'],['地块现场观测',state.records.length,'条']].map(([label,value,unit])=>`<div class="cc-kpi"><span>${label}</span><strong>${value}<small>${unit}</small></strong></div>`).join('')}<div class="cc-summary-action"><button data-action="new-plot">登记监测地块 ↗</button><small>最新影像 ${esc(state.latest_scene)}</small></div></div><div class="cc-grid">
    <div class="cc-left">${source+grids}</div>
    <div class="cc-center">${spatial+curve}</div>
    <div class="cc-right">${current+archive+engines}</div>
  </div>`;
}

function timeline(rows){return rows.length?`<div class="timeline">${[...rows].sort((a,b)=>b.date.localeCompare(a.date)).map(r=>`<div class="timeline-item"><time>${esc(r.date)} · ${esc(r.operator)}</time><p>${esc(conclusions[r.conclusion])+(r.fvc==null?'':' · 实测覆盖度 '+pct(r.fvc))}</p><p>${esc(r.note)}</p>${r.evidence?`<small class="muted">现场资料 ${esc(r.evidence)}</small>`:''}</div>`).join('')}</div>`:`<div class="empty"><strong>暂无现场观测</strong></div>`}
function greening(){return greeningView(selectPlot())}
function assessment(){const p=state.plots.find(p=>p.id===selected),a=state.assessments.find(a=>a.plot_id===selected);return heading('VEGETATION RECOVERY','恢复评价','',`<button data-page="greening">查看盖度变化 ↗</button>${selectPlot()}`)+`<div class="layout"><div class="panel"><div class="panel-head"><h2>${esc(p.name)} · 恢复轨迹</h2></div><div class="panel-body"><p>${esc(greenComparison(a))}</p><div class="chart-labels"><span>NDVI · 卫星观测</span>${a.baseline==null?'':'<span>黄虚线 · 历史同期中位数</span>'}</div>${trend(a)}<div class="three-col"><div><span class="muted">植被类型</span><p>${esc(p.vegetation||'待登记')}</p></div><div><span class="muted">边界来源</span><p>${esc(p.source)}</p></div></div><details><summary class="muted">查看历次观测与筛选条件</summary><p class="section-note">有效陆地占比 ≥ ${(a.quality_threshold*100).toFixed(0)}%　·　历史同期中位数取自历年同日前后 30 天内至少 3 次观测</p><div class="table-wrap"><table><thead><tr><th>日期</th><th>NDVI</th><th>有效陆地</th></tr></thead><tbody>${[...a.series].reverse().map(r=>`<tr><td>${esc(r.date)}</td><td>${fmt(r.ndvi)}</td><td>${pct(r.land_valid_fraction)}</td></tr>`).join('')}</tbody></table></div></details></div></div>${focusCard(a)}</div><div class="two-col section-gap"><div class="panel"><div class="panel-head"><h2>现场植被观测</h2><button class="small" data-action="survey">＋ 记录观测</button></div><div class="panel-body">${timeline(a.surveys)}</div></div></div>`}
function miniGeometry(geometry) {
  const width = 670, height = 342;
  const ring = geometry.coordinates[0].map(point => mineImagePoint(point, width, height));
  const onMap = ring.every(([x,y]) => x >= 0 && y >= 0 && x <= width && y <= height);
  const xs = ring.map(([x]) => x), ys = ring.map(([,y]) => y);
  const left = Math.min(...xs), top = Math.min(...ys);
  const right = Math.max(...xs), bottom = Math.max(...ys);
  const w = Math.max(1, (right-left)*1.8, (bottom-top)*2.8);
  const h = w/2.5;
  const x = (right+left-w)/2, y = (bottom+top-h)/2;
  // For plots extending beyond the image, show the boundary alone.
  const backdrop = onMap ? `<image href="${mineBasemap.url}" width="${width}" height="${height}" opacity=".76"/>` : '';
  return `<figure class="plot-map"><svg class="plot-mini" viewBox="${x} ${y} ${w} ${h}" role="img" aria-label="地块边界">
    ${backdrop}<polygon vector-effect="non-scaling-stroke" points="${ring.map(point=>point.join(',')).join(' ')}"/>
  </svg><figcaption>${onMap ? 'Sentinel-2 · '+mineBasemap.date+' · 登记边界' : '登记边界示意'}</figcaption></figure>`;
}
function plotCard(plot) {
  const observation = state.assessments.find(row => row.plot_id === plot.id);
  return `<article class="panel plot-card">
    <div class="panel-head"><h2>${esc(plot.name)}</h2><span class="muted">${esc(plot.id)}</span></div>
    <div class="plot-detail">${miniGeometry(plot.geometry)}
      <div class="plot-info">
        ${observation ? `<div class="focus-title"><h3>最近有效 NDVI</h3>${badge(observation.status)}</div>
          <div class="ndvi-number">${fmt(observation.latest?.ndvi)}<small>${esc(observation.latest?.date || '待补采')}</small></div>` : ''}
        <dl class="meta-list">
          ${pair('植被类型',esc(plot.vegetation))}
          ${pair('边界来源',esc(plot.source))}
        </dl>
        <div class="actions">
          <button data-action="edit-plot" data-id="${esc(plot.id)}">编辑档案</button>
          <button data-action="inspect" data-id="${esc(plot.id)}">恢复评价 ↗</button>
        </div>
      </div>
    </div>
  </article>`;
}

function plots() {
  const real=state.plots.filter(p=>p.kind==='restoration'), refs=state.plots.filter(p=>p.kind==='reference');
  const register='<button data-action="new-plot" class="primary">＋ 登记监测地块</button>';
  const title=heading('RESTORATION ARCHIVE','监测地块','',register+'<a href="/api/v21/zones" download="西露天矿工程地块.geojson">下载工程地块</a><button data-action="export-boundaries">导出网格与登记地块</button>');
  const cards=real.length ? `<div class="plot-archive">${real.map(plotCard).join('')}</div>`
    : `<div class="panel empty"><strong>暂无登记地块</strong></div>`;
  return title + engineeringList() + cards + `<div class="panel section-gap">
    <div class="panel-head"><h2>历史观测网格</h2><span class="muted">${refs.length} 个区域 · 历史卫星影像</span></div>
    <div class="table-wrap"><table>
      <thead><tr><th>区域</th><th>类型</th><th>来源</th><th>操作</th></tr></thead>
      <tbody>${refs.map(p=>`<tr><td>${esc(p.id+' · '+p.name)}</td><td>历史遥感观测区</td><td>${esc(p.source)}</td>
        <td><button class="link-button" data-action="inspect" data-id="${esc(p.id)}">查看观测 ↗</button></td></tr>`).join('')}</tbody>
    </table></div>
  </div>`;
}
function data(){const scenes=[...state.scenes,...(state.additional_scenes||[])].sort((a,b)=>b.date.localeCompare(a.date)),busy=state.jobs.some(j=>j.status==='running');return heading('','数据来源','',`<button data-action="analyze" class="primary" ${busy?'disabled':''}>${busy?'正在分析…':'更新地块指标'}</button>`)+discoveryView(selectPlot(),state.as_of)+`<div class="panel"><h2>矿区全时段卫星台账</h2><p><a href="#remote?ledger=1">过境、缺失与年度产品版本 ↗</a>　<a href="/api/pro/remote/passes.csv" download>下载逐景清单 ↓</a></p></div>`+`<div class="panel"><div class="panel-head"><h2>地块观测数据来源</h2><span class="muted">Sentinel-2 ${state.scenes.length} 景 · 其他产品 ${scenes.length-state.scenes.length} 景 · ${state.plots.length} 个观测地块</span></div><div class="table-wrap"><table><thead><tr><th>数据</th><th>来源</th><th>内容</th><th>规格 / 数量</th></tr></thead><tbody><tr><td>卫星影像</td><td><a href="https://registry.opendata.aws/sentinel-2-l2a-cogs/" target="_blank" rel="noopener noreferrer">Sentinel-2 / AWS ↗</a>、<a href="https://planetarycomputer.microsoft.com/dataset/sentinel-2-l2a" target="_blank" rel="noopener noreferrer">Planetary Computer ↗</a>、NASA HLS</td><td>真彩、多光谱、云雪质量层</td><td>10–30 m · ${scenes.length} 景</td></tr><tr><td>地形高程</td><td><a href="https://registry.opendata.aws/copernicus-dem/" target="_blank" rel="noopener noreferrer">Copernicus DEM / AWS 开放数据 ↗</a></td><td>矿坑三维地形</td><td>GLO-30 · 30 m</td></tr><tr><td>地块边界</td><td>项目地块档案</td><td>观测区与登记地块边界</td><td>GeoJSON · ${state.plots.length} 个</td></tr><tr><td>地块现场观测</td><td>现场观测表</td><td>实测覆盖度与现场描述</td><td>${state.assessments.reduce((n,a)=>n+a.surveys.length,0)} 条</td></tr></tbody></table></div></div><div class="two-col section-gap"><div class="panel"><div class="panel-head"><h2>地块指标更新记录</h2><button class="small" data-action="refresh">刷新</button></div><div class="panel-body">${state.jobs.length?state.jobs.map(j=>`<div class="job"><span class="badge">${({running:'分析中',succeeded:'已完成',failed:'计算失败',interrupted:'已中断'})[j.status]||esc(j.status)}</span> ${esc(j.label)}<small class="muted"> ${esc(j.created.slice(0,16))}</small>${j.status==='failed'?'<p>请检查影像和地块边界后重新计算。</p>':''}</div>`).join(''):'<div class="empty">点击“更新地块指标”计算各地块的植被指数。</div>'}</div></div><div class="panel"><div class="panel-head"><h2>地块指标说明</h2></div><div class="panel-body"><dl class="meta-list">${pair('植被指数','NDVI = (近红外 − 红光) / (近红外 + 红光)')}${pair('质量筛选','剔除云、云影及云边缘干扰')}${pair('同期背景','历年同期 ±30 天观测中位数')}${pair('变化量','最近 NDVI − 同期背景')}${pair('评价信息','物候、观测质量、现场调查')}</dl></div></div></div><div class="panel section-gap"><div class="panel-head"><h2>历史网格植被指数预测</h2><select id="model-cell" aria-label="历史观测网格" class="plot-select"><option>G1</option><option>G2</option></select></div><div class="readout">从 ${esc(state.models.origin)} 起预测各观测区的 NDVI</div><div class="panel-body"><div class="model-grid" id="model-grid">${modelCards('G1')}</div></div></div><div class="panel section-gap"><div class="panel-head"><h2>卫星影像目录 <span class="muted">${scenes.length} 景</span></h2><input class="search" id="scene-search" placeholder="影像编号或日期" aria-label="检索卫星影像"></div><div class="table-wrap" style="max-height:360px"><table><thead><tr><th>获取日期</th><th>影像编号</th><th>处理级别</th><th>源文件</th></tr></thead><tbody id="scene-rows">${sceneRows(scenes)}</tbody></table></div></div>`}

function modelCards(cell){return (state.models.engines||[]).map(e=>{const o=e.outputs?.find(o=>o.cell_id===cell);return `<div class="model-card"><div class="focus-title"><h3>${esc(e.name)}</h3><span class="muted">${e.horizon_days} 天</span></div>${o?`<div class="quantiles">${[['10% 分位',o.q10?.at(-1)],['预测中位数',o.q50?.at(-1)],['90% 分位',o.q90?.at(-1)]].map(([k,v])=>`<div><span class="muted">${k}</span><strong>${fmt(v)}</strong></div>`).join('')}</div><small class="muted">${cell} · ${e.horizon_days} 天后的 NDVI</small>`:'<p class="muted">该区域暂无预测值</p>'}</div>`}).join('')}
function sceneRows(scenes,query=''){return scenes.filter(s=>JSON.stringify(s).toLowerCase().includes(query.toLowerCase())).map(s=>`<tr><td>${esc(s.date||s.datetime?.slice(0,10)||s.properties?.datetime?.slice(0,10)||'—')}</td><td>${esc(s.item_id||s.id||s.scene_id||'—')}</td><td>${({'hls-s30':'HLS S30','hls-l30':'HLS L30'})[s.collection]||'Sentinel-2 L2A'}</td><td>${/^https:\/\//.test(s.source||'')?`<a href="${esc(s.source)}" target="_blank" rel="noopener noreferrer">原始影像 ↗</a>`:'—'}</td></tr>`).join('')||'<tr><td colspan="4">未找到匹配影像</td></tr>'}
const lastPageRoute = new Map();
let disposeView = () => {};
const plotPages = new Set(['overview','assessment','greening','data']);
function pageHash(name, values) {
  const query = new URLSearchParams(values).toString();
  return '#' + name + (query ? '?' + query : '');
}
function navigate(name, values) {
  let destination = values ? pageHash(name, values) : lastPageRoute.get(name) || pageHash(name);
  if (!values && regions.current && ['brief','field','inspection','remote','overview','xilutian','plots','assessment','greening','data'].includes(name)) {
    const query=new URLSearchParams(destination.split('?')[1]);
    if(query.get('zone_id')!==regions.current){
      // A period, survey or monitoring unit from another leaf cannot travel with the zone.
      const params={zone_id:regions.current};
      if(name==='field')params.tab='samples';
      if(plotPages.has(name))params.plot=selected;
      destination=pageHash(name,params);
    }
  }
  if (location.hash !== destination) location.hash = destination;
}
let terrainUnavailable = false;
async function render(){const revision=++renderSeq;terrain?.destroy();terrain=null;
  disposeView();
  disposeView = () => {};
  const [requested, query] = location.hash.slice(1).split('?');
  const params = new URLSearchParams(query);
  page=({engineering:'field',tasks:'inspection'})[requested]||requested||'brief';
  if(!Object.hasOwn(titles,page))page='brief';
  const renderedPage = page;
  let mountedHash = location.hash;
  const isCurrent = () => revision === renderSeq && location.hash === mountedHash;
  const saveRoute = values => {
    if (!isCurrent()) return;
    const next = pageHash(renderedPage, values);
    if (mountedHash !== next) history.replaceState(history.state, '', next);
    mountedHash = next;
    lastPageRoute.set(renderedPage, next);
    if(siteById(values.zone_id)) regions.current=values.zone_id;
    else if(['field','overview','remote','assessment','greening','plots','data'].includes(renderedPage))regions.current='';
  };
  lastPageRoute.set(page, pageHash(page, params));
  if (plotPages.has(page) && params.has('plot')) selected = params.get('plot');
  document.body.dataset.workbenchPage = page;
  document.body.classList.toggle('pro-page',Object.hasOwn(professionalViews,page));document.body.classList.toggle('west-page',page==='xilutian');document.body.classList.toggle('overview-page',page==='overview');if(!state.plots.some(p=>p.id===selected))selected=state.plots[0].id;$('#breadcrumb').textContent=titles[page];document.querySelectorAll('nav [data-page]').forEach(a=>{a.classList.toggle('active',a.dataset.page===page);a.setAttribute('aria-current',a.dataset.page===page?'page':'false')});const view=$('#view');const mount = professionalViews[page] || (page==='xilutian' && mountWestMine);
  view.onclick = view.onchange = view.onsubmit = null;
  const clean=params.get('zones')==='off' && !params.has('zone_id');
  // Data-bound pages need a real site to request a report, inspection or survey.
  // Keep the site selector and show the imagery until a site is chosen again.
  if(clean && page!=='overview' && page!=='xilutian'){
    regions.current='';
    view.innerHTML=heading('',titles[page])+'<section class="panel clean-view">'+overviewSelector()+
      '<div class="terrain-wrap"><img class="clean-photo" alt="西露天矿卫星影像" src="'+overviewPhoto.url+'">'+
      '<canvas class="zone-plan" width="1376" height="684"></canvas><div class="sat-caption" hidden><time></time><span></span></div></div>'+
      imageTimeline(overviewPhoto)+'</section>';
    mountOverview(view,NO_ZONES,id=>{
      if(id===NO_ZONES)return;
      navigate(page,{...(plotPages.has(page)?{plot:selected}:{}),...(id?{zone_id:id}:{})});
    },{required:['brief','inspection','remote'].includes(page)});
    disposeView=mountTimeline(view,overviewPhoto,photo=>{
      overviewPhoto=photo;
      view.querySelector('.clean-photo').src=photo.url;
    },{session:timelineSession,notify:toast});
    return;
  }
  if(mount){
    const onDispose = callback => { if(isCurrent()) disposeView = callback; else callback(); };
    try{await mount(view,api,isCurrent,{params,saveRoute,onDispose})}
    catch(error){if(isCurrent())view.textContent='读取'+titles[page]+'失败。'+error.message}
    return
  }
  view.innerHTML=({overview,assessment,greening,plots,data})[page]();
  const historic=page==='assessment'||page==='greening'||page==='data';
  if(historic){
    const section=document.createElement('section');
    section.className='panel zone-context';
    section.innerHTML=overviewSelector()+'<div class="zone-readout" aria-live="polite" hidden></div>';
    view.querySelector('.page-heading').after(section);
    const label=document.createElement('h2');
    label.className='historic-heading';
    const source=state.plots.find(p=>p.id===selected);
    label.textContent=(source.kind==='reference'?'历史观测网格':'登记地块')+' · '+source.id+' '+source.name;
    section.after(label);
  }
  if(view.querySelector('.zone-overview')){
    const plotScope=plotPages.has(page)?{plot:selected}:{};
    mountOverview(view,clean?NO_ZONES:params.get('zone_id')||'',id=>{
      if(id===NO_ZONES && page!=='overview'){navigate(page,{...plotScope,zones:'off'});return}
      saveRoute(id===NO_ZONES?{...plotScope,zones:'off'}:id?{...plotScope,zone_id:id}:plotScope);
      if(page==='plots'){
        for(const row of view.querySelectorAll('[data-engineering-id]'))row.hidden=!!id && row.dataset.engineeringId!==id;
      }
      if(historic && page!=='data')showRegionReadout(view.querySelector('.zone-readout'),id);
      if(page==='overview')terrain?.zones(id);
    });
  }
  if(page==='overview')disposeView=mountTimeline(view,overviewPhoto,(photo,image)=>{
    overviewPhoto=photo;
    const planar=view.querySelector('.map-fallback');
    if(planar && image){
      image.className=planar.className;
      image.alt=planar.alt;
      planar.replaceWith(image);
    }else if(planar)planar.src=photo.url;
    terrain?.photo(photo.url,image);
  },{session:timelineSession,notify:toast});
  if(page==='greening'||page==='data'){const context={api,plot:state.plots.find(p=>p.id===selected),asOf:state.as_of,instance:state.instance_id,toast};(page==='greening'?mountGreening:mountDiscovery)(view,context)}if(page==='overview'&&terrainMode==='3d'){const canvas=$('#terrain');try{if(revision!==renderSeq||!canvas.isConnected)return;const initialTexture=overviewPhoto.url;const instance=await mountTerrain(canvas,$('#terrain-labels'),regions.cells.map(c=>({...c,published:true})),selected,()=>{},{texture:initialTexture,style:terrainStyle,camera:{azimuth:0,pitch:1.2,distance:1.03}});if(revision!==renderSeq||!canvas.isConnected){instance.destroy();return}terrain=instance;terrain.zones(view.querySelector('[data-overview-site]').value);if(initialTexture!==overviewPhoto.url)terrain.photo(overviewPhoto.url);terrain.exaggerate(exaggeration)}catch(e){if(isCurrent() && canvas.isConnected){terrainUnavailable=true;terrainMode='2d';render()}}}}

async function refresh(){const seq=++loadSeq;const [next]=await Promise.all([api('/api/snapshot'+($('#asof').value?'?as_of='+$('#asof').value:'')),loadRegions(api)]);if(seq!==loadSeq)return;state=next;$('#asof').value=state.as_of;await render();clearTimeout(pollTimer);if(state.jobs.some(j=>j.status==='running'))pollTimer=setTimeout(()=>refresh().catch(e=>toast(e.message)),2500)}
function input(name,label,value='',type='text',extra=''){return `<label>${label}<input name="${name}" type="${type}" value="${esc(value??'')}" ${extra}></label>`}
function options(name,label,items,value){return `<label>${label}<select name="${name}">${Object.entries(items).map(([k,v])=>`<option value="${k}" ${k===value?'selected':''}>${v}</option>`).join('')}</select></label>`}
function noteField(){return '<label class="full">记录内容<textarea name="note" required maxlength="3000" placeholder="填写植被状况、观测条件或复查结果"></textarea></label>'}
function openForm(title,html,submit){$('#dialog-title').textContent=title;$('#form-fields').innerHTML=html;$('#form-error').textContent='';$('#form').onsubmit=async e=>{e.preventDefault();if(saving)return;saving=true;const b=$('#form button[type=submit]');b.disabled=true;try{await submit(Object.fromEntries(new FormData($('#form'))));$('#dialog').close();await refresh();toast('已保存至项目档案')}catch(e){$('#form-error').textContent=e.message}finally{saving=false;b.disabled=false}};$('#dialog').showModal()}
function plotForm(p){openForm(p?'编辑监测地块':'登记监测地块',`<p class="form-hint">选择地块边界文件，或在下方粘贴边界。每次登记一个地块，坐标采用 WGS84 经纬度。</p><div class="form-grid">${input('name','地块名称',p?.name,'text','required maxlength="80"')}${input('vegetation','植被类型',p?.vegetation,'text','maxlength="80" list="plot-vegetation"')}<datalist id="plot-vegetation">${(state.mine_vegetation?.names||[]).map(name=>`<option value="${esc(name)}"></option>`).join('')}</datalist>${options('vegetation_stage','植被生长阶段',{unknown:'未知',establishing:'建植初期',established:'群落已建立'},p?.vegetation_stage||'unknown')}${input('established_on','建植日期（选填）',p?.established_on,'date')}<label class="full">边界资料来源<input name="source" value="${esc(p?.source||'')}" required maxlength="300" placeholder="环评附图、测绘成果或边界文件名称"></label><label class="full">导入 GeoJSON 文件<input id="geometry-file" type="file" accept=".json,.geojson"></label><label class="full">边界 GeoJSON<textarea name="geometry" required style="font-family:Consolas,monospace;font-size:11px" placeholder='{"type":"Polygon","coordinates":[…]}'>${p?esc(JSON.stringify(p.geometry)):''}</textarea></label><label class="full">观测排除区（可选）<textarea name="exclusions" placeholder="[]">${p?.exclusions?.length?esc(JSON.stringify(p.exclusions,null,2)):''}</textarea><small>用 GeoJSON 多边形数组标出道路、永久设施或保留裸岩。</small></label></div>`,async v=>{let g=JSON.parse(v.geometry);const exclusions=JSON.parse(v.exclusions.trim()||'[]');if(g.type==='FeatureCollection'){if(g.features.length!==1)throw Error('文件中请只保留一个地块');g=g.features[0].geometry}else if(g.type==='Feature')g=g.geometry;const saved=await api('/api/plots',{...v,geometry:g,exclusions,...(p?{id:p.id,version:p.version}:{})});selected=saved.id;
if(plotPages.has(page))history.replaceState(history.state,'',pageHash(page,{plot:selected}));});$('#geometry-file').onchange=async e=>{try{const f=e.target.files[0];if(f.size>500000)throw Error('请选择 500 KB 以内的边界文件');const v=JSON.parse(await f.text());$('#form [name=geometry]').value=JSON.stringify(v)}catch(e){$('#form-error').textContent=e.message}}}
function recordForm(){openForm('记录现场植被观测',`<p class="form-hint">${esc(state.plots.find(p=>p.id===selected).name)}</p><div class="form-grid">${input('date','记录日期',today(),'date','required')}${input('operator','记录人','','text','required maxlength="80"')}${options('conclusion','现场结论',conclusions,'normal')}${input('fvc','样方覆盖度（%）','','number','min="0" max="100" step="0.1"')}${input('evidence','照片 / 记录编号','','text','required')}${noteField()}</div>`,v=>api('/api/surveys',{...v,plot_id:selected,fvc:v.fvc===''?null:+v.fvc/100}))}
function download(name,v){const a=document.createElement('a'),url=URL.createObjectURL(new Blob([JSON.stringify(v,null,2)],{type:'application/json;charset=utf-8'}));a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
document.addEventListener('click',async e=>{const skip=e.target.closest('.skip-link');if(skip){e.preventDefault();$('#view').focus();return}const nav=e.target.closest('[data-page]');if(nav){e.preventDefault();const target=nav.dataset.page;
if(nav.dataset.route!==undefined)navigate(target,new URLSearchParams(nav.dataset.route));
else if(nav.closest('#view')&&plotPages.has(target))navigate(target,{plot:selected,...(regions.current?{zone_id:regions.current}:{})});
else navigate(target);$('#sidebar').classList.remove('open');$('#menu-toggle').setAttribute('aria-expanded','false');return}if(e.target.closest('#menu-toggle')){const open=$('#sidebar').classList.toggle('open');$('#menu-toggle').setAttribute('aria-expanded',String(open));return}const mode=e.target.closest('[data-mapmode]');if(mode){terrainMode=mode.dataset.mapmode;render();return}const style=e.target.closest('[data-terrain-style]');if(style){terrainStyle=style.dataset.terrainStyle;terrain?.style(terrainStyle);document.querySelectorAll('[data-terrain-style]').forEach(b=>b.classList.toggle('active',b.dataset.terrainStyle===terrainStyle));return}const pin=e.target.closest('[data-cell]');if(pin){selected=pin.dataset.cell;
  if(regions.cells.some(c=>c.id===selected) && !regions.grids)updateGrids(true);
  history.replaceState(history.state,'',pageHash(page,{plot:selected,...(regions.current?{zone_id:regions.current}:{})}));render();return}const b=e.target.closest('[data-action]');if(!b)return;const act=b.dataset.action;try{if(act==='new-plot')plotForm();else if(act==='edit-plot')plotForm(state.plots.find(p=>p.id===b.dataset.id));else if(act==='inspect'){if(page==='assessment'){history.replaceState(history.state,'',pageHash(page,{plot:b.dataset.id}));render()}else navigate('assessment',{plot:b.dataset.id})}else if(act==='survey')recordForm();else if(act==='goto-assessment')navigate('assessment',{plot:selected});else if(act==='map-in')terrain?.zoom(-.15);else if(act==='map-out')terrain?.zoom(.15);else if(act==='map-top')terrain?.top();else if(act==='map-reset')terrain?.reset();else if(act==='map-style'){terrain?.style($('#terrain')?.dataset.style==='satellite'?'technical':'satellite')}else if(act==='refresh')await refresh();else if(act==='analyze'){b.disabled=true;await api('/api/analyze',{});await refresh();toast('已启动地块遥感计算')}else if(act==='export-boundaries')download('矿绿先锋_地块边界.geojson',await api('/api/boundaries'))}catch(e){toast(e.message)}});
document.addEventListener('clear-zones',()=>navigate(page,{zones:'off'}));
document.addEventListener('change',e=>{
  if(e.target.matches('[data-select=plot]')){history.replaceState(history.state,'',pageHash(page,{plot:e.target.value,...(regions.current?{zone_id:regions.current}:{})}));render()}if(e.target.id==='model-cell')$('#model-grid').innerHTML=modelCards(e.target.value)});
document.addEventListener('input',e=>{if(e.target.id==='exaggeration'){exaggeration=+e.target.value;terrain?.exaggerate(exaggeration);$('#exaggeration-label').textContent=exaggeration.toFixed(1)+'×'}if(e.target.id==='scene-search')$('#scene-rows').innerHTML=sceneRows([...state.scenes,...(state.additional_scenes||[])].sort((a,b)=>b.date.localeCompare(a.date)),e.target.value)});
$('#asof').onchange=()=>refresh().catch(e=>toast(e.message));$('#close-dialog').onclick=$('#cancel-dialog').onclick=()=>{if(!saving)$('#dialog').close()};$('#export').onclick=async()=>{try{download('矿绿先锋_地块观测评估_'+state.as_of+'.json',await api('/api/export?as_of='+state.as_of));toast('地块评价已导出')}catch(e){toast(e.message)}};window.addEventListener('hashchange',()=>{if(state){window.scrollTo(0,0);render()}});
try{token=(await api('/api/session')).token;await refresh();if(state.mode==='demo'||new URLSearchParams(location.search).get('demo')==='1'){$('.top-actions').insertAdjacentHTML('afterbegin','<span class="demo-banner">演示工作区</span>')}}catch(e){$('#view').innerHTML=`<div class="panel empty"><strong>工作空间暂未连接</strong>${esc(e.message)}<br><button onclick="location.reload()">重新连接</button></div>`}
