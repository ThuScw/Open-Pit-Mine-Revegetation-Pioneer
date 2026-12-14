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
  const paths=[];
  const ordered=[...features].sort((a,b)=>Number(a.properties.id===selected)-Number(b.properties.id===selected));
  for(const f of ordered){
    const active=f.properties.id===selected, path=new Path2D();
    for(const poly of polygons(f))for(const ring of poly){
      ring.forEach((coord,i)=>{const [x,y]=point(coord);if(i)path.lineTo(x,y);else path.moveTo(x,y);});path.closePath();
    }
    if(!raster){context.fillStyle=active?'#b3ce5438':'#25465740';context.fill(path,'evenodd');}
    context.strokeStyle=active?'#ffe694':'#d1edf1';context.lineWidth=active?3:1.5;
    context.setLineDash(f.properties.eligible?[]:[5,4]);context.stroke(path);context.setLineDash([]);
    paths.push({id:f.properties.id,path});
  }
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
    const [study,design,cover]=await Promise.all([api('/api/v21/assessment'),api('/api/v21/zones'),api('/api/v21/fcover')]);
    if(!current())return;
    const coverLayers=cover.observations.filter(r=>r.corners_wgs84).map(r=>({
      id:'fcover_'+r.item_id,label:'绿色植被覆盖度 · '+r.acquired_utc.slice(0,10),date:r.acquired_utc.slice(0,10),
      corners:r.corners_wgs84,preview:r.fcover_preview,resolution_m:10
    }));
    const layers=[...coverLayers,...study.maps];
    const el=document.createElement('article');el.className='west-study';
    el.innerHTML='<div class="page-heading"><div><h1>西露天矿绿化检测与修复评估</h1>'+
      '<p>以环评附图为分区参考，查看卫星观测、同季变化和检验结果。</p></div>'+
      '<a class="west-link" href="/api/v21/assessment" download="西露天矿2.1分区评估.json">下载评估数据</a></div>'+
      '<div class="west-controls"><label>参考分区<select data-zone>'+options(study.zones,'id',z=>z.name)+'</select></label>'+
      '<label>卫星图层<select data-layer><option value="">真彩与环评参考边界（2025-07-11）</option>'+options(layers,'id',m=>m.label)+'</select></label>'+
      '<a href="/api/v21/zones" download="西露天矿参考分区.geojson">下载分区 GeoJSON</a></div>'+
      '<div class="west-columns"><section class="west-card"><h2>分区位置与卫星分布</h2><canvas width="900" height="465" aria-label="卫星指标与参考分区叠加图"></canvas>'+
      '<p class="west-caption" data-legend></p></section><section class="west-card" data-zone-info></section></div>'+
      '<section class="west-card" data-cover></section><section class="west-card" data-comparison></section><section class="west-card" data-phenology></section><section class="west-card" data-observations></section>'+
      '<section class="west-card" data-validation></section>';
    view.replaceChildren(el);
    const zoneSelect=el.querySelector('[data-zone]'),layerSelect=el.querySelector('[data-layer]'),canvas=el.querySelector('canvas');
    const savedZone=route.params.get('zone_id');
    if(study.zones.some(z=>z.id===savedZone))zoneSelect.value=savedZone;
    let passId=route.params.get('pass');
    const savedLayer=route.params.get('layer');
    layerSelect.value=savedLayer === '' || layers.some(layer=>layer.id===savedLayer) ? savedLayer :
      coverLayers.find(m=>m.date==='2025-07-11')?.id||study.maps.find(m=>m.id==='msavi2')?.id||layers[0]?.id||'';
    const saveSelection=()=>route.saveRoute({zone_id:zoneSelect.value,layer:layerSelect.value,pass:passId || ''});
    let token=0,paths=[],cachedRaster=null;
    const basemap=new Image();
    basemap.onload=()=>{if(el.isConnected && !layerSelect.value)map();};
    basemap.src='/assets/mine_truecolour.png';
    function chosen() {return study.zones.find(z=>z.id===zoneSelect.value);}
    function map() {paths=drawMap(canvas,design.features,chosen().id,cachedRaster,layerSelect.value?null:basemap);}
    async function changeLayer(){
      saveSelection();
      const revision=++token, layer=layers.find(m=>m.id===layerSelect.value), legend=el.querySelector('[data-legend]');
      cachedRaster=null;map();
      if(!layer){legend.textContent='Sentinel-2 真彩 · 2025-07-11。黄色为所选分区，虚线为仅可定位的范围。';return;}
      legend.textContent='正在读取原始网格…';
      try{
        if(layer.preview){
          const image=new Image();image.src='/api/v21/rasters/'+encodeURIComponent(layer.preview.split('/').pop());
          await image.decode();if(!el.isConnected||revision!==token)return;
          cachedRaster={image,layer};map();
          legend.textContent='SNAP 绿色植被覆盖度 · '+layer.date+' · 10 米 · 棕色 0%，黄色 50%，深绿 100%。透明为缺测或模型域外。';return;
        }
        const file=layer.url.split('/').pop();
        const grid=await api('/api/v21/maps/'+encodeURIComponent(file));
        if(!el.isConnected||revision!==token)return;
        cachedRaster={grid,layer};map();
        const period=layer.date||[layer.before_date,layer.after_date].filter(Boolean).join(' 至 ')||layer.year||'历史参照';
        legend.textContent=layer.label+' · '+period+' · '+layer.resolution_m+' 米网格 · 空白为观测或统计范围以外。';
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
      const z=chosen(), f=design.features.find(f=>f.properties.id===z.id);
      const choices=z.observations.slice().sort((a,b)=>b.date.localeCompare(a.date));
      const box=el.querySelector('[data-zone-info]');
      const props=f.properties;
      box.innerHTML='<h2>'+escape(z.name)+'</h2><p class="west-caption">设计面积 '+num(z.area_ha)+' 公顷 · 评估核心 '+num(z.analysis_area_ha)+' 公顷 · 边界内缩 '+
        num(props.spatial_uncertainty_m,0)+' 米。</p><p class="west-caption">'+escape(props.design?.planned_vegetation||'')+'</p>'+
        (z.eligible?'':'<p>本区仅显示参考范围。'+escape((props.spatial_limitations||[]).join(' '))+'</p>')+'<label>查看过境日<select data-pass>'+
        options(choices,'scene_id',r=>r.date+' · '+r.resolution_m+' m')+'</select></label><div data-stats></div>';
      const pass=box.querySelector('[data-pass]');
      if(choices.some(r=>r.scene_id===passId))pass.value=passId;
      function observe(){
        passId=pass.value;
        saveSelection();
        const r=choices.find(row=>row.scene_id===pass.value);
        box.querySelector('[data-stats]').innerHTML= r?'<div class="west-stats">'+
          cell('有效地表面积',num(r.quality.valid_ha)+' ha')+cell('缺测面积',num(r.quality.missing_ha)+' ha')+
          Object.entries(metricNames).filter(([k])=>k!=='bsi').map(([k,label])=>cell(label,num(r.indices[k]?.mean,3))).join('')+
          '</div><p class="west-caption">'+escape(statusNames[r.quality.status]||r.quality.status)+' · 2.0 固定端点覆盖度估计 '+
          num(r.baseline_2_0?.mean_fvc_pct,1)+'% · 光谱指数无量纲。</p>':'暂无有效影像。';
      }
      pass.onchange=observe;observe();
      pass.disabled=!choices.length;if(!choices.length){pass.closest('label').hidden=true;box.querySelector('[data-stats]').textContent='本区不发布定量统计。';}
      el.querySelector('[data-observations]').innerHTML='<h2>逐景测量</h2>'+observationTable(z);
      renderComparisons(el.querySelector('[data-comparison]'),z);
      renderCover(el.querySelector('[data-cover]'),z,cover);
      renderPhenology(el.querySelector('[data-phenology]'),z);
      if(z.spectral_strata_2021){
        const result=z.spectral_strata_2021;
        const area=result.area_by_class_ha;
        el.querySelector('[data-phenology]').insertAdjacentHTML('beforeend','<h3>'+escape(result.date)+' 盛夏地表判别</h3><p>采用空间分块留出的多波段模型，按 '+result.resolution_m+' 米网格统计。</p><div class="west-stats">'+
          [['背景','background'],['低植被','low'],['林木冠层','tree'],['光谱未定','ambiguous'],['缺测','missing']].map(([k,key])=>cell(k,num(area[key])+' ha')).join('')+
          '</div><a href="/api/v21/strata" download="西露天矿2021盛夏地表判别.geojson">下载类别斑块</a>');
      }
      map();
    }
    canvas.onclick=e=>{
      const b=canvas.getBoundingClientRect(), x=(e.clientX-b.left)*canvas.width/b.width,y=(e.clientY-b.top)*canvas.height/b.height;
      const hit=paths.slice().reverse().find(p=>canvas.getContext('2d').isPointInPath(p.path,x,y,'evenodd'));
      if(hit){zoneSelect.value=hit.id;renderZone();}
    };
    zoneSelect.onchange=renderZone;layerSelect.onchange=changeLayer;
    renderZone();renderValidation(el.querySelector('[data-validation]'),study.validation);
    await changeLayer();
  }catch(error){if(current())view.textContent='西露天矿观测读取失败：'+error.message;}
}

function renderCover(box,zone,cover){
  box.innerHTML='<h2>绿色植被覆盖度估计</h2><p>使用各卫星型号的 SNAP 生物物理模型、红绿近红外反射率与实际观测角度。两列均按同一批质量合格、处于模型适用范围的 10 米像元计算。</p>';
  const rows=cover.observations.filter(r=>r.zones[zone.id]?.paired_pixels);
  if(!rows.length){box.insertAdjacentHTML('beforeend','<p>该分区无可发布的覆盖度估计。</p>');return;}
  box.insertAdjacentHTML('beforeend','<div class="west-scroll"><table><thead><tr><th>过境日期</th><th>两法共同有效面积 ha</th><th>SNAP 覆盖度</th><th>2.0 覆盖度</th><th>两法均值差（百分点）</th><th>原生数据</th></tr></thead><tbody>'+
    rows.map(r=>{const z=r.zones[zone.id];const file=r.raster.split('/').pop();return '<tr><td>'+escape(r.acquired_utc.slice(0,10))+'</td><td>'+num(z.paired_ha)+'</td><td>'+num(z.official_fcover_mean_pct,1)+'%</td><td>'+num(z.ndvi_fvc_mean_pct,1)+'%</td><td>'+num(z.delta_mean_pp,1)+'</td><td><a download="'+escape(file)+'" href="/api/v21/rasters/'+encodeURIComponent(file)+'">GeoTIFF</a></td></tr>';}).join('')+
    '</tbody></table></div><p class="west-caption">两法差异量化了模型选择对结果的影响。现场覆盖度误差仍待同期独立样方验证。</p>');
  const pairs=cover.time_pairs.filter(p=>p.scopes[zone.id]?.common_pixels);
  if(pairs.length)box.insertAdjacentHTML('beforeend','<h3>两期共同像元的覆盖度变化</h3><div class="west-scroll"><table><thead><tr><th>基期</th><th>评估期</th><th>共同有效 ha</th><th>占核心范围</th><th>SNAP 变化（百分点）</th><th>2.0 变化（百分点）</th></tr></thead><tbody>'+
    pairs.map(p=>{const r=p.scopes[zone.id];return '<tr><td>'+escape(p.before_date)+'</td><td>'+escape(p.after_date)+'</td><td>'+num(r.common_ha)+'</td><td>'+pct(r.common_fraction_of_scope)+'</td><td>'+num(r.snap_change_mean_pp)+'</td><td>'+num(r.ndvi_fvc_change_mean_pp)+'</td></tr>';}).join('')+'</tbody></table></div>');
}

function renderComparisons(box,z){
  box.innerHTML='<h2>同季变化</h2><p class="west-caption">共同有效地表上的配对观测。两期变化可能受物候、地面扰动和观测条件影响。</p>';
  const pairs=z.reference_2021_2025_comparisons||[];
  if(!pairs.length){box.insertAdjacentHTML('beforeend','<p>当前分区缺少可比较的同期观测。</p>');return;}
  const table=document.createElement('div');table.className='west-scroll';
  table.innerHTML='<table><thead><tr><th>基期</th><th>评估期</th><th>共同有效 ha</th><th>Δ MSAVI2</th><th>95% 空间区间</th><th>Δ NIRv</th><th>增强候选 ha</th><th>减弱候选 ha</th></tr></thead><tbody>'+
    pairs.map(p=>'<tr><td>'+escape(p.before_date)+'</td><td>'+escape(p.after_date)+'</td><td>'+num(p.quality.common_ha)+'</td><td>'+num(p.indices.msavi2.mean_delta,3)+'</td><td>'+
      (p.indices.msavi2.ci95?.map(v=>num(v,3)).join(' 至 ')||'—')+'</td><td>'+num(p.indices.nirv.mean_delta,3)+'</td><td>'+num(p.change.increase_candidate_ha)+'</td><td>'+num(p.change.decrease_candidate_ha)+'</td></tr>').join('')+'</tbody></table>';
  box.append(table);
  box.insertAdjacentHTML('beforeend','<a href="/api/v21/change" download="西露天矿最新同期变化斑块.geojson">下载地图所示的最近一期盛夏变化斑块</a>');
}

function renderPhenology(box,z){
  const observations=z.phenology||[];
  box.innerHTML='<h2>林木与低植被的季相差异</h2><p class="west-caption">按 2021 地表覆盖参照分层，比较盛夏与春季或秋季共同有效像元的 MSAVI2 差值。低植被参照包含灌草等地类。各年沿用历史分层。</p>';
  if(!observations.length){box.insertAdjacentHTML('beforeend','<p>缺少合格配对。</p>');return;}
  box.insertAdjacentHTML('beforeend','<div class="west-scroll"><table><thead><tr><th>盛夏过境日</th><th>对照过境日</th><th>共同有效 ha</th><th>林木参照</th><th>低植被参照</th><th>背景参照</th></tr></thead><tbody>'+
    observations.map(p=>'<tr><td>'+escape(p.summer_date)+'</td><td>'+escape(p.shoulder_date)+'</td><td>'+num(p.common_ha)+'</td>'+
      ['tree','low','background'].map(k=>'<td>'+num(p.strata[k]?.msavi2?.mean,3)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>');
}

function renderValidation(box,v){
  box.innerHTML='<h2>精度与参照</h2><p>同年 ESA WorldCover 用于类别对照，历史 WRI / Meta 树冠高度用于检验高木本结构。地表类别、树冠结构与现场植被覆盖度分别解释。</p>'+
    '<a href="/api/v21/references" download="卫星参照资料来源.json">下载来源与产品定义</a>';
  const names={v2_fixed_fvc:'2.0 固定覆盖阈值',tuned_ndvi:'训练区调优 NDVI 阈值',fit_ndvi:'重新拟合 NDVI',summer_spectral:'盛夏多光谱',seasonal_spectral:'多季多光谱'};
  if(!Object.keys(v.models||{}).length)return;
  box.insertAdjacentHTML('beforeend','<p class="west-caption">2021 年核心范围，空间分块留出；同一批像元对比。低植被召回衡量被检出为有植被的比例。</p><div class="west-scroll"><table><thead><tr><th>方法</th><th>对照像元</th><th>平衡准确率</th><th>低植被召回</th><th>植被精确率</th><th>树冠结构相关系数</th></tr></thead><tbody>'+
    Object.entries(v.models).map(([key,m])=>{const q=m.design_core;return '<tr><td>'+escape(names[key]||key)+'</td><td>'+num(q.n_pixels,0)+'</td><td>'+pct(q.balanced_accuracy)+'</td><td>'+pct(q.recall_by_reference?.low?.rate)+'</td><td>'+pct(q.precision_vegetation)+'</td><td>'+num(q.independent_sensor_structure?.spearman_tall_canopy_share,3)+'</td></tr>';}).join('')+'</tbody></table></div>');
  const test=v.paired_comparisons.seasonal_spectral_vs_fit_ndvi?.design_core;
  if(test)box.insertAdjacentHTML('beforeend','<p class="west-caption">多季多光谱对重新拟合 NDVI 的平衡准确率差 '+num(test.balanced_accuracy_delta_pp)+' 个百分点，空间分块 95% 区间 '+test.ci95_pp.map(x=>num(x)).join(' 至 ')+'。参照地图与模型共享部分卫星输入，检测一致率须和现场精度分开解读。</p>');
}
