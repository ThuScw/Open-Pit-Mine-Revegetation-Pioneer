// UI-only hierarchy. All queries keep the original leaf ID and geometry.
import {mineImagePoint} from './mine-basemap.js';

// Display-only selection. Never send this value as a feature or unit identifier.
export const NO_ZONES='none';
const mainNames = {'west-end':'西端帮', north:'北帮', east:'东端帮', south:'南帮', service:'服务厂'};
const labels = {
  'west-28-5':'西端帮（28-5）', 'road-w1200-e100':'1 号公路 W1200–E100',
  'west-conservation':'西端帮保护保育', 'repair-works':'运修厂辅助再生',
  'north-w200-e2000':'北帮 W200–E2000', 'east-end':'东端帮生态修复区',
  'south-w500-e3000':'南帮 W500–E3000', 'service-yard':'服务厂保护保育',
};
let request;
export const regions = {sites:[], cells:[], current:'', grids:false};
try { regions.grids=sessionStorage.getItem('mine-grids')==='1'; } catch {}
export function loadRegions(api) {
  if (!request) request=Promise.all([api('/api/v21/zones'),api('/api/map')]).then(([design,map])=>{
    regions.design=design;
    regions.cells=map.cells;
    regions.sites=design.features.map(({properties:p,geometry})=>({
      id:p.id, parent:p.parent_id, main:mainNames[p.parent_id], name:labels[p.id] || p.name,
      title:p.name, area:p.area_ha, eligible:p.eligible, geometry,
    }));
    return regions;
  }).catch(error=>{request=null;throw error});
  return request;
}
export const siteById=id=>regions.sites.find(s=>s.id===id);

// Keep every existing form's leaf select (including custom monitoring units).
// Only the leaf emits a bubbling change, so one choice triggers one evaluation.
const pickers=new WeakMap();
export function zonePicker(select, {optional=false, title='工程地块'}={}) {
  if(!select || !regions.sites.length) return;
  if(pickers.has(select)){pickers.get(select).refresh();return}
  const label=select.closest('label');
  const wrap=document.createElement('div');
  wrap.className='zone-picker';
  const parent=document.createElement('select');
  parent.dataset.mainZone='';
  const main=document.createElement('label');
  main.append('主区',parent);
  label.before(wrap);
  wrap.append(main,label);
  label.replaceChildren(document.createTextNode(title),select);
  const clearable=!optional && title==='工程地块';
  const group=id=>id===NO_ZONES?NO_ZONES:!id?'':(siteById(id)?.parent ?? 'custom');
  let choices=[];
  function choose(id){
    const key=group(id);
    parent.value=key;
    const subset=choices.filter(o=>o.value===NO_ZONES || key===NO_ZONES || group(o.value)===key);
    select.replaceChildren(...subset);
    select.value=id;
    label.firstChild.data=key==='custom'?parent.selectedOptions[0].textContent:title;
    wrap.dataset.parent=key;
    describe();
  }
  function describe(){
    select.title=siteById(select.value)?.title || select.selectedOptions[0]?.textContent || '';
  }
  function refresh(){
    const value=select.value;
    choices=[...select.options].filter(o=>o.value!==NO_ZONES);
    if(clearable)choices.unshift(new Option('无',NO_ZONES));
    const keys=new Set(choices.map(o=>group(o.value)));
    for(const option of choices){
      const site=siteById(option.value);
      if(site)option.textContent=site.name;
      if(!option.value)option.textContent=optional?'无':'全部地块';
    }
    const extra=choices.some(o=>o.value==='near_mine')?'矿区参照':'其他范围';
    const groups=Object.keys(mainNames).filter(key=>keys.has(key));
    if(keys.has(''))groups.unshift('');
    if(clearable)groups.unshift(NO_ZONES);
    if(keys.has('custom'))groups.push('custom');
    parent.replaceChildren(...groups.map(key=>new Option(key===NO_ZONES?'无':key==='custom'?extra:(mainNames[key] || (optional?'无':'全部主区')),key)));
    choose(value);
  }
  parent.addEventListener('change',event=>{
    event.stopPropagation();
    const first=choices.find(o=>group(o.value)===parent.value);
    if(first)chooseZone(select,first.value);
  });
  select.addEventListener('change',event=>{
    if(group(select.value)!==parent.value)choose(select.value);
    describe();
    if(clearable && select.value===NO_ZONES){
      if(regions.grids)updateGrids(false);
      if(!select.hasAttribute('data-overview-site')&&!select.hasAttribute('data-zone')){
        event.stopImmediatePropagation();
        select.dispatchEvent(new CustomEvent('clear-zones',{bubbles:true}));
      }
    }
  },true);
  pickers.set(select,{refresh,choose});
  refresh();
}

export function chooseZone(select,id){
  const picker=pickers.get(select);
  if(picker) picker.choose(id);
  else select.value=id;
  select.dispatchEvent(new Event('change',{bubbles:true}));
}

export function updateGrids(on) {
  regions.grids=on;
  try {sessionStorage.setItem('mine-grids',on?'1':'0')} catch {}
  document.querySelectorAll('[data-grid-switch]').forEach(input=>{
    input.checked=on;
    input.dispatchEvent(new Event('redraw'));
  });
}
export function gridSwitch(target,redraw) {
  const control=document.createElement('label');
  control.className='zone-layer';
  const field=document.createElement('input');
  field.type='checkbox';
  field.dataset.gridSwitch='';
  field.checked=regions.grids;
  field.addEventListener('change',e=>{e.stopPropagation();updateGrids(field.checked)});
  field.addEventListener('redraw',redraw);
  control.append(field,'历史观测网格');
  target.append(control);
  return control;
}
export function outline(geometry,point){
  const path=new Path2D();
  const shapes=geometry.type==='Polygon'?[geometry.coordinates]:geometry.coordinates;
  for(const poly of shapes)for(const ring of poly){
    ring.forEach((xy,i)=>{const [x,y]=point(xy);if(i)path.lineTo(x,y);else path.moveTo(x,y)});
    path.closePath();
  }
  return path;
}
export const zoneTone=(s,selected)=>s.id===selected?'#ffe48b':s.eligible?'#6af0d1':'#f3b781';
export function drawZones(ctx,point,selected,weight=1,fill=true){
  const paths=[];
  if(selected===NO_ZONES)return paths;
  ctx.save();
  for (const s of [...regions.sites].sort((a,b)=>(a.id===selected)-(b.id===selected))){
    const path=outline(s.geometry,point), active=s.id===selected;
    const tone=zoneTone(s,selected);
    ctx.setLineDash(s.eligible?[]:[5*weight,3*weight]);
    if(fill){
      ctx.fillStyle=tone+(active?'40':'15');ctx.fill(path,'evenodd');
    }
    ctx.lineWidth=(active?2.8:1.55)*weight;
    ctx.strokeStyle=tone;
    ctx.stroke(path);
    paths.push({id:s.id,path});
  }
  ctx.restore();
  return paths;
}
export function drawGrids(ctx,point,weight=1,labels=true){
  if(!regions.grids)return;
  ctx.save();
  for(const cell of regions.cells){
    const path=outline(cell.geometry,point);
    ctx.lineWidth=2.4*weight;
    ctx.strokeStyle='#0718226b';
    ctx.stroke(path);
    ctx.lineWidth=1.1*weight;
    ctx.strokeStyle='#f2fcffdf';
    ctx.setLineDash([6*weight,5*weight]);ctx.stroke(path);ctx.setLineDash([]);
    if(!labels)continue;
    const [x,y]=point(cell.center);
    ctx.fillStyle='#092134db';ctx.fillRect(x-13*weight,y-10*weight,26*weight,20*weight);
    ctx.fillStyle='#f2fcff';ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.font='600 '+(12*weight)+'px sans-serif';ctx.fillText(cell.id,x,y);
  }
  ctx.restore();
}
export function rasterProjection([nw,ne,,sw],x,y,w,h){
  const a=ne[0]-nw[0],b=sw[0]-nw[0],c=ne[1]-nw[1],d=sw[1]-nw[1];
  return ([lon,lat])=>[x+w*(d*(lon-nw[0])-b*(lat-nw[1]))/(a*d-b*c),
    y+h*(a*(lat-nw[1])-c*(lon-nw[0]))/(a*d-b*c)];
}
export function overviewSelector(){
  return '<div class="zone-overview"><label>工程地块<select data-overview-site></select></label><div class="zone-actions"></div>'+
    '<div class="zone-detail"><span></span><div><a data-jump>分区评估 ↗</a><a data-brief-jump>复绿简报 ↗</a></div></div></div>';
}
export function mountOverview(view,selected,onSelect,{required=false}={}){
  const bar=view.querySelector('.zone-overview'),leaf=bar.querySelector('[data-overview-site]');
  leaf.replaceChildren(...(required?[]:[new Option('全部地块','')]),...regions.sites.map(s=>new Option(s.name,s.id)));
  if(selected===NO_ZONES)leaf.prepend(new Option('无',NO_ZONES));
  leaf.value=selected===NO_ZONES?NO_ZONES:siteById(selected)?.id || '';
  zonePicker(leaf);
  const canvas=view.querySelector('.zone-plan');
  const actions=bar.querySelector('.zone-actions');
  if(!view.querySelector('.terrain-wrap'))actions.textContent='修复工程';
  let hits=[];
  function draw(){
    const s=siteById(leaf.value);
    const note=bar.querySelector('.zone-detail span');
    const clear=leaf.value===NO_ZONES;
    const legend=view.querySelector('.zone-map-key');
    if(legend)legend.hidden=clear;
    note.textContent=clear?'抚顺西露天矿 · 全景':s?`${s.main} · 设计 ${s.area.toFixed(4)} 公顷 · ${s.eligible?'核心区评估':'局部观测'}`:'5 个主区 · 8 个地块 · 设计 200 公顷';
    bar.querySelector('[data-jump]').href=s?'#xilutian?zone_id='+encodeURIComponent(s.id):clear?'#xilutian?zones=off':'#xilutian';
    const brief=bar.querySelector('[data-brief-jump]');
    brief.hidden=!s;
    if(s)brief.href='#brief?zone_id='+encodeURIComponent(s.id);
    if(canvas){
      const ctx=canvas.getContext('2d');
      ctx.clearRect(0,0,canvas.width,canvas.height);
      const pt=p=>mineImagePoint(p,1340,684);
      hits=drawZones(ctx,pt,leaf.value,1.8);
      drawGrids(ctx,pt,1.9);
    }
    onSelect(leaf.value);
  }
  if(view.querySelector('.terrain-wrap'))gridSwitch(actions,draw);
  leaf.onchange=draw;
  if(canvas){
    const hitTest=e=>{
      const b=canvas.getBoundingClientRect();
      const x=(e.clientX-b.left)*canvas.width/b.width;
      const y=(e.clientY-b.top)*canvas.height/b.height;
      return hits.find(q=>canvas.getContext('2d').isPointInPath(q.path,x,y,'evenodd'));
    };
    canvas.onpointermove=e=>{
      const hit=hitTest(e);
      canvas.title=siteById(hit?.id)?.title || '';
      canvas.style.cursor=hit?'pointer':'default';
    };
    canvas.onclick=e=>{
      const hit=hitTest(e);
      if(hit)chooseZone(leaf,hit.id);
    };
  }
  draw();
}
