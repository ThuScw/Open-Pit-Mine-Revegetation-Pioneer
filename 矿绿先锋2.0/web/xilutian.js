import {mountSamples,localDataUrl} from './local-samples.js';
import {NO_ZONES,zonePicker,chooseZone,gridSwitch,drawGrids,drawZones,regions} from './regions.js';
import {mineBasemap, photoOptions, photoFor, photoLabel} from './mine-basemap.js';
const escape = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const num = (value, n=2) => value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toFixed(n);
const pct = value => value == null ? '—' : num(value * 100, 1) + '%';
const cell = (label, value) => '<div><span>' + escape(label) + '</span><strong>' + escape(value) + '</strong></div>';
const options = (rows, key, label) => rows.map(r => '<option value="' + escape(r[key]) + '">' + escape(label(r)) + '</option>').join('');
const colorsByLayer={
  qa:{0:'#495661',1:'#50a480',2:'#5699ce'}, change:{1:'#8e9896',2:'#61b875',3:'#ce815a'},
  spectral_strata_2021:{1:'#b0957b',2:'#bdc678',3:'#328a5a',4:'#8e94a0'},
  worldcover_2021:{10:'#1e7f49',20:'#b2ad64',30:'#a5ca74',40:'#ddcb7a',50:'#c98780',60:'#bb9a77',70:'#d8eaf2',80:'#517eac',90:'#57a594',95:'#317769',100:'#b9b9a4'}
};
const fallbackColors=['#9c8779','#a5c981','#388556','#9e9ca5','#dca765','#6498b1'];
function classColor(layer,key){
  const keys=Object.keys(layer.categories||{});
  return colorsByLayer[layer.id]?.[key]||fallbackColors[Math.max(0,keys.indexOf(String(key)))%fallbackColors.length];
}

function polygons(feature) {
  return feature.geometry.type === 'MultiPolygon' ? feature.geometry.coordinates : [feature.geometry.coordinates];
}

const baseCorners=[[123.839777,41.860781],[123.920492,41.860163],
  [123.920051,41.829363],[123.839374,41.829981]];
function drawMap(canvas, features, selected, raster, basemap) {
  const context = canvas.getContext('2d');
  const points = features.flatMap(f => polygons(f).flat(2));
  const xs = points.map(p=>p[0]), ys=points.map(p=>p[1]);
  const bounds = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  const [west,south,east,north]=bounds;
  const ratio=Math.cos((north+south)*Math.PI/360);
  const scale=Math.min((canvas.width-56)/((east-west)*ratio),(canvas.height-56)/(north-south));
  const centerX=(west+east)/2,centerY=(south+north)/2;
  const point=([x,y])=>[canvas.width/2+(x-centerX)*scale*ratio,canvas.height/2-(y-centerY)*scale];
  context.clearRect(0,0,canvas.width,canvas.height);
  context.fillStyle='#101e29';context.fillRect(0,0,canvas.width,canvas.height);
  if(!raster && basemap?.naturalWidth){
    const [nw,ne,,sw]=baseCorners.map(point);
    const w=basemap.naturalWidth,h=basemap.naturalHeight;
    context.save();context.setTransform((ne[0]-nw[0])/w,(ne[1]-nw[1])/w,(sw[0]-nw[0])/h,(sw[1]-nw[1])/h,nw[0],nw[1]);
    context.drawImage(basemap,0,0);context.restore();
  }
  if(raster?.image){
    const [nw,ne,,sw]=raster.layer.corners.map(point);
    const img=raster.image,w=img.naturalWidth,h=img.naturalHeight;
    context.save();context.imageSmoothingEnabled=false;
    context.setTransform((ne[0]-nw[0])/w,(ne[1]-nw[1])/w,(sw[0]-nw[0])/h,(sw[1]-nw[1])/h,nw[0],nw[1]);
    context.drawImage(img,0,0);context.restore();
  }else if(raster){
    const {grid,layer}=raster;
    const w=grid.width,h=grid.height,pixels=document.createElement('canvas');
    pixels.width=w;pixels.height=h;
    const pctx=pixels.getContext('2d'), data=pctx.createImageData(w,h);
    const range=layer.range || [0,1];
    const differential=layer.color_ramp==='diverging';
    const palette=Object.fromEntries(Object.keys(layer.categories||{}).map(key=>{
      const color=classColor(layer,key);
      return [key,[1,3,5].map(k=>parseInt(color.slice(k,k+2),16))];
    }));
    for(let i=0;i<w*h;i++){
      const v=Array.isArray(grid.values[0])?grid.values[Math.floor(i/w)][i%w]:grid.values[i];
      if(v==null || !Number.isFinite(v) || v===grid.nodata)continue;
      const t=Math.max(0,Math.min(1,(v-range[0])/(range[1]-range[0]||1)));
      const colors=differential?[[190,106,67],[221,223,201],[39,150,100]]:[[100,78,61],[186,191,122],[33,145,96]];
      const j=t<.5?0:1,f=2*t-j;
      for(let k=0;k<3;k++)data.data[i*4+k]=palette[v]?.[k]??(colors[j][k]*(1-f)+colors[j+1][k]*f);
      data.data[i*4+3]=238;
    }
    pctx.putImageData(data,0,0);
    const [nw,ne,,sw]=grid.corners.map(point);
    context.save();context.imageSmoothingEnabled=false;
    context.setTransform((ne[0]-nw[0])/w,(ne[1]-nw[1])/w,(sw[0]-nw[0])/h,(sw[1]-nw[1])/h,nw[0],nw[1]);
    context.drawImage(pixels,0,0);context.restore();
  }
  const paths=drawZones(context,point,selected,1.2,!raster);
  drawGrids(context,point,1.35);
  const meterPx=scale/111320;
  const len=meterPx*500;
  context.fillStyle='#e6f1e9';context.fillRect(22,canvas.height-19,len,3);
  context.font='15px sans-serif';context.fillText('500 m',22,canvas.height-25);
  context.fillText('N ↑',canvas.width-45,24);
  return paths;
}

const metricNames={ndvi:'NDVI',msavi2:'土壤校正 MSAVI2',nirv:'近红外植被反射 NIRv',ndre:'红边 NDRE',bsi:'裸土 BSI'};
const statusNames={accepted:'可用',partial:'部分可用',no_valid:'无有效观测',insufficient:'样本不足'};

function observationTable(zone) {
  const rows=zone.observations.slice().sort((a,b)=>b.date.localeCompare(a.date));
  return '<div class="west-scroll"><table><thead><tr><th>过境日</th><th>网格</th><th>有效地表 ha</th><th>NDVI</th><th>MSAVI2</th><th>NIRv</th><th>NDRE</th></tr></thead><tbody>'+
    rows.map(r=>'<tr><td>'+escape(r.date)+'</td><td>'+escape(r.resolution_m)+' m</td><td>'+num(r.quality.valid_ha)+'</td>'+
      ['ndvi','msavi2','nirv','ndre'].map(k=>'<td>'+num(r.indices[k]?.mean,3)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
}

export async function mountWestMine(view, api, current, route) {
  view.innerHTML='<div class="empty">正在读取西露天矿分区观测…</div>';
  try{
    const [study,design,cover,samples]=await Promise.all([api('/api/v21/assessment'),regions.design || api('/api/v21/zones'),api('/api/v21/fcover'),api(localDataUrl)]);
    if(!current())return;
    const coverLayers=cover.observations.filter(r=>r.corners_wgs84).map(r=>({
      id:'fcover_'+r.item_id,label:'绿色植被覆盖度 · '+r.acquired_utc.slice(0,10),date:r.acquired_utc.slice(0,10),
      corners:r.corners_wgs84,preview:r.fcover_preview,resolution_m:10
    }));
    const layers=[...coverLayers,...study.maps];
    const el=document.createElement('article');el.className='west-study';
    el.innerHTML='<div class="page-heading"><div><h1>西露天矿分区评估</h1>'+
      '</div>'+
      '<a class="west-link" href="/api/v21/assessment" download="西露天矿分区评估.json">下载评估数据</a></div>'+
      '<div class="west-controls"><label>参考分区<select data-zone>'+options(study.zones,'id',z=>z.name)+'</select></label>'+
      '<label>卫星图层<select data-layer><optgroup label="指标与变化">'+options(study.maps,'id',m=>m.label)+'</optgroup>'+photoOptions(mineBasemap.date,['2025-10-19','2026-10-19'])+'<optgroup label="植被盖度">'+options(coverLayers,'id',m=>m.label)+'</optgroup></select></label>'+
      '<a href="/api/v21/zones" download="西露天矿参考分区.geojson">下载分区 GeoJSON</a></div>'+
      '<div class="west-columns"><section class="west-card"><h2>分区位置与卫星分布</h2><canvas width="900" height="465" aria-label="卫星指标与参考分区叠加图"></canvas>'+
      '<p class="west-caption" data-legend></p></section><section class="west-card" data-zone-info></section></div>'+
      '<section class="west-card" data-comparison></section><section class="west-card" data-cover></section><section class="west-card" data-phenology></section><section class="west-card" data-observations></section>'+
      '<section class="west-card" data-validation></section>';
    view.replaceChildren(el);
    const zoneSelect=el.querySelector('[data-zone]'),layerSelect=el.querySelector('[data-layer]'),canvas=el.querySelector('canvas');
    const savedZone=route.params.get('zone_id');
    if(study.zones.some(z=>z.id===savedZone))zoneSelect.value=savedZone;
    if(!savedZone && route.params.get('zones')==='off'){
      zoneSelect.prepend(new Option('无',NO_ZONES));
      zoneSelect.value=NO_ZONES;
    }
    zonePicker(zoneSelect);
    gridSwitch(el.querySelector('.west-controls'),map);
    let passId=route.params.get('pass');
    const savedLayer=route.params.get('layer');
    layerSelect.value=layers.some(layer=>layer.id===savedLayer) || photoFor(savedLayer) ? savedLayer : mineBasemap.date;
    let samplePeriod=route.params.get('period');
    const saveSelection=()=>route.saveRoute(zoneSelect.value===NO_ZONES?{zones:'off',layer:layerSelect.value}:
      {zone_id:zoneSelect.value,layer:layerSelect.value,pass:passId || '',...(samplePeriod?{period:samplePeriod}:{})});
    let token=0,paths=[],cachedRaster=null;
    const basemap=new Image();
    basemap.onload=()=>{if(el.isConnected && photoFor(layerSelect.value))map();};
    function chosen() {return study.zones.find(z=>z.id===zoneSelect.value);}
    function map() {
      paths=drawMap(canvas,design.features,zoneSelect.value,cachedRaster,photoFor(layerSelect.value)?basemap:null);
      const photo=photoFor(layerSelect.value);
      const detail=el.querySelector('[data-photo-sample]');
      if(detail){
        const obs=samples.zones[zoneSelect.value]?.observations.find(r=>r.date===photo?.date && r.satellite===photo.satellite);
        detail.textContent=obs?obs.date+' · '+(obs.n?obs.n+' 个有效像元，平均盖度 '+num(obs.snap)+'%':'无有效像元'):'';
      }
      if(photo)el.querySelector('[data-legend]').textContent='Sentinel-2 真彩 · '+photoLabel(photo)+' · 10 米'+
        (zoneSelect.value===NO_ZONES?'':' · 黄色为所选地块，虚线为局部观测地块。');
    }
    async function changeLayer(){
      saveSelection();
      const revision=++token, layer=layers.find(m=>m.id===layerSelect.value), legend=el.querySelector('[data-legend]');
      cachedRaster=null;map();
      if(!layer){
        const pic=photoFor(layerSelect.value);
        basemap.src=pic.url;
        map();
        return;
      }
      legend.textContent='正在加载所选图层…';
      try{
        if(layer.preview){
          const image=new Image();image.src='/api/v21/rasters/'+encodeURIComponent(layer.preview.split('/').pop());
          await image.decode();if(!el.isConnected||revision!==token)return;
          cachedRaster={image,layer};map();
          legend.textContent='SNAP 绿色植被覆盖度 · '+layer.date+' · 10 米 · 棕色 0%，黄色 50%，深绿 100%。透明处无盖度估值。';return;
        }
        const file=layer.url.split('/').pop();
        const grid=await api('/api/v21/maps/'+encodeURIComponent(file));
        if(!el.isConnected||revision!==token)return;
        cachedRaster={grid,layer};map();
        const period=layer.date||[layer.before_date,layer.after_date].filter(Boolean).join(' 至 ')||layer.year||'历史参照';
        legend.textContent=layer.label+' · '+period+' · '+layer.resolution_m+' 米网格 · 着色区域为有效观测范围。';
        if(layer.categories){
          for(const [key,label] of Object.entries(layer.categories)){
            const swatch=document.createElement('span');swatch.className='west-key';
            const dot=document.createElement('i');dot.style.background=classColor(layer,key);
            swatch.append(dot,document.createTextNode(label));legend.append(swatch);
          }
        }else{legend.append(' 色阶由棕至绿，范围 '+layer.range.join(' 至 ')+'。');}
      }catch(error){if(revision===token)legend.textContent='图层读取失败：'+error.message;}
    }
    function renderZone(){
      const z=chosen(),local=samples.zones[z?.id];
      const download=el.querySelector('.west-link');
      download.hidden=!z;
      download.href=local?localDataUrl:'/api/v21/assessment';
      download.download=local?'西露天矿局部观测.json':'西露天矿分区评估.json';
      el.classList.toggle('west-clear',!z);
      for(const key of ['zone-info','comparison','cover','phenology','observations','validation']){
        el.querySelector('[data-'+key+']').hidden=!z || (!!local && ['cover','phenology','validation'].includes(key));
      }
      if(!z){
        passId=samplePeriod=null;
        if(!photoFor(layerSelect.value)){layerSelect.value=mineBasemap.date;changeLayer();}
        else {map();saveSelection()}
        return;
      }
      const f=design.features.find(f=>f.properties.id===z.id);
      if(local){
        passId=null;
        const rows=local.observations.slice().reverse();
        const usable=rows.filter(r=>r.n>0).length;
        const info=el.querySelector('[data-zone-info]');
        info.innerHTML='<h2>'+escape(z.name)+'</h2><p class="west-caption">局部观测 · '+escape(local.label)+' · 至少 1 个有效像元计 1 景</p>'+
          '<div class="west-stats">'+cell('设计面积',num(z.area_ha,4)+' ha')+cell('附图面积',num(f.properties.geometry_area_ha,4)+' ha')+
          cell('采样位置',local.points.length+' 个')+cell('有效过境',usable+' / '+rows.length+' 景')+'</div>'+
          '<p>'+escape(f.properties.design?.planned_vegetation)+'</p><p class="west-caption" data-photo-sample></p>';
        const obs=el.querySelector('[data-observations]');
        obs.innerHTML='<h2>历次卫星观测</h2><p class="west-caption">单景均值取当日有效像元，跨年对照取同期配对像元。</p>'+
          '<div class="west-scroll"><table><thead><tr><th>过境日</th><th>卫星</th><th>有效像元</th><th>平均盖度</th></tr></thead><tbody>'+
          rows.map(r=>'<tr><td><a href="#" data-local-photo="'+r.date+'-'+r.satellite+'">'+r.date+'</a></td><td>'+r.satellite+'</td><td>'+r.n+
          ' / '+local.points.length+'</td><td>'+(r.n?num(r.snap)+'%':'—')+'</td></tr>').join('')+'</tbody></table></div>';
        obs.onclick=e=>{
          const a=e.target.closest('[data-local-photo]');
          if(!a)return;
          e.preventDefault();
          const photo=photoFor(a.dataset.localPhoto)||photoFor(a.textContent);
          if(photo){layerSelect.value=photo.id;changeLayer();canvas.scrollIntoView({block:'center'})}
        };
        let first=true;
        mountSamples(el.querySelector('[data-comparison]'),local,z.id,samplePeriod,row=>{
          samplePeriod=row.id;
          if(!first){
            const best=row.pairs.slice().sort((a,b)=>b.n-a.n).find(p=>photoFor(p.after));
            if(best){
              layerSelect.value=photoFor(best.after).id;
              changeLayer();
            }
          }
          first=false;
          saveSelection();
        });
        map();return;
      }
      samplePeriod=null;
      el.querySelector('[data-observations]').onclick=null;
      const imageForPass=r=>r&&(photoFor(r.date+'-'+r.scene_id.slice(0,3))||photoFor(r.date));
      const choices=z.observations.slice().sort((a,b)=>b.date.localeCompare(a.date));
      const box=el.querySelector('[data-zone-info]');
      const props=f.properties;
      box.innerHTML='<h2>'+escape(z.name)+'</h2><p class="west-caption">规划面积 '+num(z.area_ha)+' 公顷 · 分析区 '+num(z.analysis_area_ha)+' 公顷 · 边界内缩 '+
        num(props.spatial_uncertainty_m,0)+' 米。</p><p class="west-caption">'+escape(props.design?.planned_vegetation||'')+'</p>'+
        '<label>查看过境日<select data-pass>'+
        options(choices,'scene_id',r=>r.date+' · '+r.scene_id.slice(0,3)+' · '+(r.quality.status==='accepted'?r.resolution_m+' m':statusNames[r.quality.status]||'缺测'))+'</select></label><div data-stats></div>';
      const pass=box.querySelector('[data-pass]');
      if(choices.some(r=>r.scene_id===passId))pass.value=passId;
      else if(choices.length)pass.value=(choices.find(r=>imageForPass(r)?.id===layerSelect.value)||choices.find(r=>r.quality.status==='accepted')||choices[0]).scene_id;
      function observe(){
        passId=pass.value;
        saveSelection();
        const r=choices.find(row=>row.scene_id===pass.value);
        box.querySelector('[data-stats]').innerHTML= r?'<div class="west-stats">'+
          cell('有效地表面积',num(r.quality.valid_ha)+' ha')+cell('缺测面积',num(r.quality.missing_ha)+' ha')+
          Object.entries(metricNames).filter(([k])=>k!=='bsi').map(([k,label])=>cell(label,num(r.indices[k]?.mean,3))).join('')+
          '</div><p class="west-caption">'+escape(statusNames[r.quality.status]||r.quality.status)+' · 植被盖度估计 '+
          num(r.baseline_2_0?.mean_fvc_pct,1)+'%。</p>':'暂无有效影像。';
      }
      pass.onchange=()=>{
        observe();
        const row=choices.find(r=>r.scene_id===pass.value);
        const photo=imageForPass(row);
        if(photo){layerSelect.value=photo.id;changeLayer();}
      };
      observe();
      pass.disabled=!choices.length;
      if(!z.eligible){
        box.querySelector('.west-caption').textContent='仅定位 · 设计面积 '+num(z.area_ha,4)+' 公顷';
        pass.closest('label').hidden=true;
        box.querySelector('[data-stats]').textContent='';
      }else if(!choices.length){
        pass.closest('label').hidden=true;
        box.querySelector('[data-stats]').textContent='该地块暂无有效卫星观测。';
      }
      el.querySelector('[data-observations]').innerHTML='<h2>历次卫星观测</h2>'+observationTable(z);
      renderComparisons(el.querySelector('[data-comparison]'),z);
      renderCover(el.querySelector('[data-cover]'),z,cover);
      renderPhenology(el.querySelector('[data-phenology]'),z);
      if(z.spectral_strata_2021){
        const result=z.spectral_strata_2021;
        const area=result.area_by_class_ha;
        el.querySelector('[data-phenology]').insertAdjacentHTML('beforeend','<h3>'+escape(result.date)+' 盛夏地表分类</h3><p>按 '+result.resolution_m+' 米网格统计。</p><div class="west-stats">'+
          [['背景','background'],['低植被','low'],['林木冠层','tree'],['光谱未定','ambiguous'],['缺测','missing']].map(([k,key])=>cell(k,num(area[key])+' ha')).join('')+
          '</div><a href="/api/v21/strata" download="西露天矿2021盛夏地表分类.geojson">下载类别斑块</a>');
      }
      map();
    }
    canvas.onclick=e=>{
      const b=canvas.getBoundingClientRect(), x=(e.clientX-b.left)*canvas.width/b.width,y=(e.clientY-b.top)*canvas.height/b.height;
      const hit=paths.slice().reverse().find(p=>canvas.getContext('2d').isPointInPath(p.path,x,y,'evenodd'));
      if(hit)chooseZone(zoneSelect,hit.id);
    };
    zoneSelect.onchange=renderZone;
    layerSelect.onchange=()=>{
      const layer=layers.find(m=>m.id===layerSelect.value);
      const day=photoFor(layerSelect.value)?.date||layer?.date||layer?.after_date;
      const satellite=photoFor(layerSelect.value)?.satellite;
      const row=chosen()?.observations.find(r=>r.date===day && (!satellite||r.scene_id.startsWith(satellite)));
      if(row){passId=row.scene_id;renderZone();}
      changeLayer();
    };
    renderZone();renderValidation(el.querySelector('[data-validation]'),study.validation);
    await changeLayer();
  }catch(error){if(current())view.textContent='西露天矿观测读取失败：'+error.message;}
}

function renderCover(box,zone,cover){
  box.innerHTML='<h2>植被盖度 · SNAP 与 NDVI 对照（10 m）</h2>';
  const rows=cover.observations.filter(r=>r.zones[zone.id]?.paired_pixels);
  if(!rows.length){box.insertAdjacentHTML('beforeend','<p>请选择有盖度观测的分区。</p>');return;}
  box.insertAdjacentHTML('beforeend','<div class="west-scroll"><table><thead><tr><th>过境日期</th><th>两法共同有效面积 ha</th><th>SNAP 覆盖度</th><th>NDVI 盖度</th><th>两法均值差（百分点）</th><th>盖度图</th></tr></thead><tbody>'+
    rows.map(r=>{const z=r.zones[zone.id];const file=r.raster.split('/').pop();return '<tr><td>'+escape(r.acquired_utc.slice(0,10))+'</td><td>'+num(z.paired_ha)+'</td><td>'+num(z.official_fcover_mean_pct,1)+'%</td><td>'+num(z.ndvi_fvc_mean_pct,1)+'%</td><td>'+num(z.delta_mean_pp,1)+'</td><td><a download="'+escape(file)+'" href="/api/v21/rasters/'+encodeURIComponent(file)+'">GeoTIFF</a></td></tr>';}).join('')+
    '</tbody></table></div>');
  const pairs=cover.time_pairs.filter(p=>p.scopes[zone.id]?.common_pixels);
  if(pairs.length)box.insertAdjacentHTML('beforeend','<h3>两期共同像元的覆盖度变化</h3><div class="west-scroll"><table><thead><tr><th>基期</th><th>评估期</th><th>共同有效 ha</th><th>占核心范围</th><th>SNAP 变化（百分点）</th><th>NDVI 法变化（百分点）</th></tr></thead><tbody>'+
    pairs.map(p=>{const r=p.scopes[zone.id];return '<tr><td>'+escape(p.before_date)+'</td><td>'+escape(p.after_date)+'</td><td>'+num(r.common_ha)+'</td><td>'+pct(r.common_fraction_of_scope)+'</td><td>'+num(r.snap_change_mean_pp)+'</td><td>'+num(r.ndvi_fvc_change_mean_pp)+'</td></tr>';}).join('')+'</tbody></table></div>');
}

function renderComparisons(box,z){
  box.innerHTML='<h2>同季植被指数变化</h2>';
  const pairs=[...z.comparisons,...(z.reference_2021_2025_comparisons||[])]
    .sort((a,b)=>b.after_date.localeCompare(a.after_date)||b.before_date.localeCompare(a.before_date));
  if(!pairs.length){box.insertAdjacentHTML('beforeend','<p>当前分区缺少可比较的同期观测。</p>');return;}
  const table=document.createElement('div');table.className='west-scroll';
  table.innerHTML='<table><thead><tr><th>基期</th><th>评估期</th><th>共同有效 ha</th><th>Δ MSAVI2</th><th>95% 空间区间</th><th>Δ NIRv</th><th>增强候选 ha</th><th>减弱候选 ha</th></tr></thead><tbody>'+
    pairs.map(p=>'<tr><td>'+escape(p.before_date)+'</td><td>'+escape(p.after_date)+'</td><td>'+num(p.quality.common_ha)+'</td><td>'+num(p.indices.msavi2.mean_delta,3)+'</td><td>'+
      (p.indices.msavi2.ci95?.map(v=>num(v,3)).join(' 至 ')||'—')+'</td><td>'+num(p.indices.nirv.mean_delta,3)+'</td><td>'+num(p.change.increase_candidate_ha)+'</td><td>'+num(p.change.decrease_candidate_ha)+'</td></tr>').join('')+'</tbody></table>';
  box.append(table);
  box.insertAdjacentHTML('beforeend','<a href="/api/v21/change" download="西露天矿最新同期变化斑块.geojson">下载最近一期同季变化斑块</a>');
}

function renderPhenology(box,z){
  const observations=z.phenology||[];
  box.innerHTML='<h2>林木与低植被的季相差异</h2><p class="west-caption">按 2021 年地类分组，比较林木、草灌和背景在盛夏与春秋两季的植被指数（MSAVI2）差值。</p>';
  if(!observations.length){box.insertAdjacentHTML('beforeend','<p>暂无可对照的春秋季影像。</p>');return;}
  box.insertAdjacentHTML('beforeend','<div class="west-scroll"><table><thead><tr><th>盛夏过境日</th><th>对照过境日</th><th>共同有效 ha</th><th>林木参照</th><th>低植被参照</th><th>背景参照</th></tr></thead><tbody>'+
    observations.map(p=>'<tr><td>'+escape(p.summer_date)+'</td><td>'+escape(p.shoulder_date)+'</td><td>'+num(p.common_ha)+'</td>'+
      ['tree','low','background'].map(k=>'<td>'+num(p.strata[k]?.msavi2?.mean,3)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>');
}

function renderValidation(box,v){
  box.innerHTML='<h2>地表分类对照</h2><p>地类参照 ESA WorldCover，树高参照 WRI / Meta 历史冠层数据。</p>'+
    '<a href="/api/v21/references" download="卫星参照资料来源.json">下载来源与产品定义</a>';
  const names={v2_fixed_fvc:'固定盖度阈值',tuned_ndvi:'分区 NDVI 阈值',fit_ndvi:'重新拟合 NDVI',summer_spectral:'盛夏多光谱',seasonal_spectral:'多季多光谱'};
  if(!Object.keys(v.models||{}).length)return;
  box.insertAdjacentHTML('beforeend','<p class="west-caption">比较 2021 年分析区同一批像元。“低植被检出率”表示草灌参照中被识别为有植被的比例。</p><div class="west-scroll"><table><thead><tr><th>方法</th><th>对照像元</th><th>平衡准确率</th><th>低植被检出率</th><th>植被精确率</th><th>树冠结构相关系数</th></tr></thead><tbody>'+
    Object.entries(v.models).map(([key,m])=>{const q=m.design_core;return '<tr><td>'+escape(names[key]||key)+'</td><td>'+num(q.n_pixels,0)+'</td><td>'+pct(q.balanced_accuracy)+'</td><td>'+pct(q.recall_by_reference?.low?.rate)+'</td><td>'+pct(q.precision_vegetation)+'</td><td>'+num(q.independent_sensor_structure?.spearman_tall_canopy_share,3)+'</td></tr>';}).join('')+'</tbody></table></div>');
  const test=v.paired_comparisons.seasonal_spectral_vs_fit_ndvi?.design_core;
  if(test)box.insertAdjacentHTML('beforeend','<p class="west-caption">多季多光谱与 NDVI 法相比，平衡准确率相差 '+num(test.balanced_accuracy_delta_pp)+' 个百分点，空间分块 95% 区间 '+test.ci95_pp.map(x=>num(x)).join(' 至 ')+'。</p>');
}
