import {siteById} from './regions.js';

const number = n => n.toFixed(2);
const signed = n => (n>0?'+':'')+number(n);
export const localDataUrl='/api/pro/remote/local_samples.json';

export function sampleDescription(sample) {
  const p=sample.comparison;
  return sample.label+' · '+p.label+'，'+p.n+' 个配对像元的平均盖度由 '+number(p.before_pct)+'% 变为 '+number(p.after_pct)+'%。'+sample.sensitivity;
}

export function sensitivity(p) {
  if(p.shift_min_pp<=0 && p.shift_max_pp>=0)return '位置偏移会改变增减方向，优先复核边界。';
  return p.positions>1?'通过筛选的各位置变化方向一致。':'仅原位置满足观测条件。';
}

function locationMap(geometry,points,matched) {
  const ring=geometry.coordinates[0], axis=n=>ring.map(p=>p[n]);
  const west=Math.min(...axis(0)),north=Math.max(...axis(1));
  const width=(Math.max(...axis(0))-west)*Math.cos(north*Math.PI/180);
  const height=north-Math.min(...axis(1));
  const scale=Math.min(720/width,202/height);
  const xy=([x,y])=>[380+((x-west)*Math.cos(north*Math.PI/180)-width/2)*scale,120+(north-y-height/2)*scale];
  const dots=points.map((p,i)=>{
    const [x,y]=xy(p);
    return '<circle cx="'+x.toFixed(2)+'" cy="'+y.toFixed(2)+'" r="2.8" fill="'+(matched.has(i)?'#5fe9c3':'#869aaf')+'"/>';
  }).join('');
  return '<svg viewBox="0 0 760 240" role="img" aria-label="配对像元中心在图示边界内的位置">'+
    '<polygon stroke="#e5c280" fill="#213c48" stroke-width="1.8" points="'+ring.map(xy).join(' ')+'"/>'+dots+'</svg>';
}

export function mountSamples(box,local,id,requested,onChange) {
  const site=siteById(id);
  const usable=local.periods.filter(p=>p.usable);
  if(!usable.length){box.textContent='当前时段配对像元不足。';return}
  const initial=usable.find(p=>p.id===requested) || usable.find(p=>p.id==='local-october-2025-2026') || usable[0];
  const section=document.createElement('section');
  section.className='sample-study';
  section.innerHTML=`<header><h2>局部观测 · <span data-location></span></h2><label>同期对照<select data-sample-period></select></label></header>
    <div data-sample-body aria-live="polite"></div>
    <details><summary>各时段配对情况</summary><div class="sample-list"><table>
      <thead><tr><th>对照时段</th><th>配对像元</th><th>平均盖度变化</th></tr></thead><tbody></tbody>
    </table></div></details>
    <div class="sample-links"><a data-sample-brief>查看同期简报 ↗</a><a href="${localDataUrl}" download="西露天矿局部观测.json">下载三处观测数据 ↓</a></div></section>`;
  section.querySelector('[data-location]').textContent=local.label;
  const select=section.querySelector('select');
  for(const row of usable)select.add(new Option(row.label,row.id,false,row===initial));
  for(const row of local.periods){
    const tr=section.querySelector('tbody').insertRow();
    for(const value of [row.label,row.n+' / '+local.points.length,row.usable?signed(row.delta_pp)+' 个百分点':'配对不足'])tr.insertCell().textContent=value;
  }
  function show(){
    const row=usable.find(p=>p.id===select.value);
    const exact=row.same_day;
    const caution=row.shift_min_pp<=0&&row.shift_max_pp>=0;
    const content=section.querySelector('[data-sample-body]');
    content.innerHTML=`<div class="sample-stats">
      <div>基期盖度<strong>${number(row.before_pct)}%</strong></div>
      <div>评估期盖度<strong>${number(row.after_pct)}%</strong></div>
      <div>变化（百分点）<strong>${signed(row.delta_pp)}</strong></div>
      <div>配对像元<strong>${row.n} / ${local.points.length}</strong></div>
      </div>
      <div class="sample-evidence"><figure>${locationMap(site.geometry,local.points,new Set(row.samples))}
        <figcaption><span>配对像元</span><span>配对不足</span>10 米 · 像元中心</figcaption></figure>
        <div><h3>位置复核</h3>
        <p>在 30 米内检验 ${row.tested} 个位置，${row.positions} 个通过筛选，平均变化 ${signed(row.shift_min_pp)} 至 ${signed(row.shift_max_pp)} 个百分点。</p>
        <strong class="${caution?'sample-attention':''}">${sensitivity(row)}</strong>
        <h3>日期复核</h3><p>${exact.usable?'仅取两年同月同日的观测，'+exact.n+' 个像元平均变化 '+signed(exact.delta_pp)+' 个百分点。':'同月同日可配对 '+exact.n+' 个像元，未达到对照要求。'}</p></div></div>
      <p data-basis></p>
      <details><summary>影像配对与计算方法</summary>
      <p>Sentinel-2 L2A · SNAP FCOVER。逐像元配对，优先同月同日，最多相差 3 天。每个像元至少 2 对日期，每个日期只用一次。两期分别取中位数，再求样本均值。配对像元至少 25 个，且覆盖至少 70% 的采样位置。</p>
      <p>用同一批影像按 NDVI 固定端点法估算，盖度变化 ${signed(row.ndvi_fvc_delta_pp)} 个百分点。</p>
      <div class="sample-list"><table><thead><tr><th>基期</th><th>评估期</th><th>配对像元数</th></tr></thead>
        <tbody>${row.pairs.map(p=>'<tr><td>'+p.before+'</td><td>'+p.after+'</td><td>'+p.n+'</td></tr>').join('')}</tbody></table></div>
      </details>`;
    content.querySelector('[data-basis]').textContent=local.basis;
    section.querySelector('[data-sample-brief]').href='#brief?'+new URLSearchParams({zone_id:id,period:row.id});
    onChange(row);
  }
  select.onchange=show;
  box.replaceChildren(section);
  show();
}
