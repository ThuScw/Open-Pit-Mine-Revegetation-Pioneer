import {zonePicker,chooseZone,siteById,regions,gridSwitch,drawGrids,drawZones,rasterProjection} from './regions.js';
const endpoint = '/api/pro/remote/phenology';
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]));
const num = (value, digits=2) => value == null ? '—' : Number(value).toFixed(digits);
const pct = value => value == null ? '—' : num(100 * value, 1) + '%';
const colors = ['#738290','#c99a75','#a8cb76','#32865f','#fee5a7','#e98573'];
const methods = {multi:'原多季', summer:'盛夏多光谱', ndvi:'NDVI 阈值法',shift:'平移校正',
  structure:'校正与冠层结构',adaptive:'结构近邻',adaptive_strict:'结构近邻 · 高纯度',grass:'草灌样本修订',prior:'沿用上年地类',fused:'历史辅助'};

Object.assign(methods,{balanced:'本版三分类',coverage:'查全优先',unweighted:'校准前',sar_only:'单用雷达',radar:'上一版雷达',radar_mix:'等权组合',radar_anchor:'筛选树冠样本'});
const candidateNames={linear:'线性判别',forest:'仅雷达',structural:'雷达与历史冠层结构',
  blend:'雷达与结构模型等权',anchor:'筛选树冠样本',consensus:'两种训练方案等权'};

function southAudit(r,ex,head,rows) {
  const d=r.diagnosis, m=r.radar_model, v=r.balanced_model;
  const trial=[...(v?['balanced','coverage','unweighted']:[]),'radar','sar_only','radar_mix','radar_anchor'];
  const total=r.multi.pairs;
  const transition=d.transition;
  const labels=['未定','背景','低植被','树冠'];
  const same=transition?.reduce((sum,row,i)=>sum+row[i],0);
  const grid=transition ? `<details><summary>两版分类对照 · ${total-same} 个位置换类</summary>
    <p>对照 2025 年同一批位置，两版有 ${same} 个像元分类相同。</p>
    ${table(['上一版 ↓ / 本版 →',...labels.slice(1),labels[0]],[1,2,3,0].map(i=>[labels[i],...[1,2,3,0].map(j=>transition[i][j])]))}
  </details>` : '';
  const reference=['multi','adaptive','grass','fused'];
  const plans={original:'原特征方案',texture:'雷达纹理与季节差',slope:'雷达纹理与地形',stages:'分步分类',ensemble:'多模型平均',selected:'本版三分类',coverage:'查全优先'};
  const modelCheck=v ? `<h4>南帮以外的分类表现</h4>
    <p>在南帮以外的 ${v.control_rows.toLocaleString("zh-CN")} 个检验像元上对照 2021 年 WorldCover 地类。</p>
    <p>本版结合${plans[v.selected]}。</p>
    ${table(['模型','背景 F1','低植被 F1','树冠 F1','宏平均 F1','背景查全','低植被查全','树冠查全'],Object.entries(v.control).map(([k,t])=>[plans[k],...t.f1.map(x=>pct(x)),pct(t.macro_f1),...t.recall.map(x=>pct(x))]))}` : '';
  const why=d.reasons ? `得分接近 ${d.reasons[0]} 个，模型分歧 ${d.reasons[1]} 个，背景绿度较高 ${d.reasons[2]} 个，缺测 ${d.reasons[3]} 个。同一位置可有多项核查原因。` : '';

  const bars=(name,counts,highlight=false)=>{
    const parts=[counts[1],counts[2],counts[3],counts[0]];
    return '<div class="sar-bar'+(highlight?' sar-selected':'')+'"><span>'+name+
      '</span><div class="sar-strip" aria-hidden="true">'+parts.map((n,i)=>
        '<i style="width:'+100*n/total+'%;background:'+colors[(i+1)%4]+'"></i>').join('')+
      '</div><b>'+parts.join(' · ')+'</b></div>';
  };
  const compare=keys=>table(['方法','CLCD 背景','CLCD 林地','IO 草灌','IO 树木'],keys.map(k=>{
    const hit=(stats,i)=>stats.matrix[i][i]+' / '+stats.classes[i].reference_n;
    return [methods[k],hit(r[k],0),hit(r[k],2),hit(r.io_2025[k],1),hit(r.io_2025[k],2)];
  }));
  const dev=Object.entries(m.dev).map(([k,v])=>[candidateNames[k]+(k===m.selected?' ✓':''),...v.f1.map(x=>pct(x)),pct(v.macro_f1)]);
  const x=d.cross;
  const notes=(d.notes||[]).map(([title,body])=>'<p><strong>'+esc(title)+'</strong>　'+esc(body)+'</p>').join('');
  return `<section class="sar-audit">
    <h3>南帮植被分类 · ${total} 个固定像元</h3>
    <p class="remote-note">2025 年植被分布　·　30 m　·　雷达、历史冠层高度与地形</p>
    <div class="sar-summary">
      <h4>各类像元数</h4>
      <div class="remote-legend">${['背景','低植被','树冠','未定'].map((label,i)=>
        '<span><i style="background:'+colors[(i+1)%4]+'"></i>'+label+'</span>').join('')}</div>
      ${trial.filter(k=>['balanced','radar','coverage'].includes(k)).map(k=>bars(methods[k],r[k].all_predictions,k===trial[0])).join('')}
      ${bars('原多季',[0,...r.multi.classes.map(c=>c.prediction_n)])}
      <p>优先核查 <strong>${d.review}</strong> 个位置。${why}</p>
      ${v?'<div class="remote-tools"><a href="'+endpoint+'/south.csv" download="南帮604个像元.csv">下载南帮逐像元表 ↓</a></div>':''}
    </div>
    ${grid}
    <a class="sar-atlas" href="${endpoint}/transfer.svg" download="南帮分类对照.svg"><img alt="南帮各方法同位置分类对照，点击下载" src="${endpoint}/transfer.svg"></a>
    <details><summary>年度地类筛查</summary>
      ${notes}
      ${table(['CLCD ↓ / IO →','背景','草灌','树木','未定'],x.map((a,i)=>[['背景','灌草','林地'][i],...a]))}
      <p>同一批位置中，${r.io_unknown} 个像元的 IO 主类占比低于 75%。</p>
      ${compare(trial)}
    </details>
    <details><summary>逐类指标与旧方法对照</summary>
      <p>各表按年度产品列出同类数与参照数。历史辅助沿用前两年 CLCD，草灌修订采用 2021 IO，光谱方法与 IO 共享 Sentinel-2 观测。</p>
      ${compare(reference)}
      <h4>CLCD · Landsat</h4>${table(head,rows(r,[...trial,...reference]))}
      <h4>IO · Sentinel-2</h4>${table(head,rows(r.io_2025,[...trial,...reference]))}
    </details>
    <details><summary>南帮以外的分类表现与雷达日期</summary>
      <p>对照区距南帮边界超过 400 米。Sentinel-1 降轨 ${m.orbit} 在两年 3 至 11 月分别有 ${m.dates[2021]}、${m.dates[2025]} 次过境，按日历差配对 ${m.pairs.length} 组。历史冠层结构来自 WRI / Meta。</p>
      ${modelCheck}
      <h4>上一版雷达分类对照</h4>
      <p>背景、低植被、树冠的样本数分别为 ${m.training.join("、")} 个。</p>
      ${table(['候选模型','背景 F1','低植被 F1','树冠 F1','宏平均 F1'],dev)}
      <p>草灌修订将 ${ex.relabelled_from[2]} 个原树冠样本改为低植被。树冠筛选方案则剔除了高度与高冠占比都偏低的样本。</p>
      ${table(['基期雷达','评估期雷达','相差天数'],m.pairs)}
    </details>
  </section>`;
}

function experiment(study,scope) {
  const ex=study.experiment, r=ex?.scopes?.[scope];
  if (!r) return '';
  const rows = (data,keys) => keys.flatMap(k=>data[k].classes.map((v,i)=>[methods[k],v.class,v.reference_n,
    v.prediction_n,data[k].matrix[i][i],pct(v.precision),pct(v.recall),pct(v.f1),data[k].abstained[i]]));
  const head=['方法','类别','参照','预测','命中','查准','查全','F1','未判'];
  const primary=['multi','adaptive','grass','fused'];
  const downloads='<div class="remote-tools"><a download href="'+endpoint+'/transfer.csv">逐像元对照 CSV ↓</a><a download href="'+endpoint+'/transfer.tif">30 m 分类与冲突图 ↓</a></div>';
  if (scope==='south-w500-e3000' && r.radar_model) return southAudit(r,ex,head,rows)+downloads;
  return '<h3>跨年分类对照 · '+r.multi.pairs+' 个像元</h3>'+
    '<p class="remote-note">历史辅助方案采用前两年的地类图。</p>'+
    '<div class="remote-metrics">'+['multi','adaptive','grass','fused'].map(k=>'<div><span>'+methods[k]+' · 背景查全</span><strong>'+pct(r[k].classes[0].recall)+'</strong></div>').join('')+'</div>'+
    '<p>采用历史信息 '+r.prior_used+' 个，绿度或分类冲突 '+r.conflicts+' 个。</p>'+
    table(head,rows(r,primary))+
    '<details><summary>低植被复核 · 另一套卫星产品</summary><p>Esri / Impact Observatory / Microsoft 2025 年图，同一批像元中取主类占比至少 75% 的子集。草灌地是低植被代理，产品也使用 Sentinel-2。与 CLCD 的类别定义不同。</p>'+
    table(head,rows(r.io_2025,primary))+'</details>'+
    '<details><summary>样本调整前后的分类表现</summary><p>背景 / 低植被 / 树冠的原训练数量为 '+ex.training.join(' / ')+
    '，修订后为 '+ex.grass_training.join(' / ')+'。</p>'+
    table(head,rows(r,['summer','shift','structure','adaptive_strict','prior']))+
    '<h4>矿区及邻近参照 · 2021 WorldCover 空间留出（含未判）</h4>'+table(head,rows(ex.worldcover_2021,['multi','adaptive','grass']))+'</details>'+
    downloads;
}

function table(headers, body) {
  const cells = (tag, row) => row.map(text => '<' + tag + '>' + esc(text) + '</' + tag + '>').join('');
  return '<div class="remote-table"><table><thead><tr>' + cells('th', headers) + '</tr></thead><tbody>' +
    body.map(row => '<tr>' + cells('td', row) + '</tr>').join('') + '</tbody></table></div>';
}

function draw(canvas, map) {
  const bitmap = document.createElement('canvas');
  bitmap.width = map.width;
  bitmap.height = map.height;
  const raw = atob(map.values);
  const ctx = bitmap.getContext('2d');
  const pixels = ctx.createImageData(map.width, map.height);
  const rgba = colors.map(color => [1,3,5].map(i => parseInt(color.slice(i, i + 2), 16)).concat(255));
  for (let i = 0; i < raw.length; i++) pixels.data.set(rgba[raw.charCodeAt(i)], i * 4);
  ctx.putImageData(pixels, 0, 0);
  const out = canvas.getContext('2d');
  out.fillStyle = '#172833';
  out.fillRect(0, 0, canvas.width, canvas.height);
  out.imageSmoothingEnabled = false;
  const scale = Math.min((canvas.width - 12) / map.width, (canvas.height - 12) / map.height);
  out.drawImage(bitmap, (canvas.width - map.width * scale) / 2, (canvas.height - map.height * scale) / 2,
    map.width * scale, map.height * scale);
  if(map.geometry?.coordinates?.[0]){
    const w=map.width*scale,h=map.height*scale;
    const project=rasterProjection(map.geometry.coordinates[0],(canvas.width-w)/2,(canvas.height-h)/2,w,h);
    const frame=new Path2D();
    frame.rect((canvas.width-w)/2,(canvas.height-h)/2,w,h);
    out.save();out.clip(frame);
    drawZones(out,project,canvas.dataset.selectedArea,1,false);
    drawGrids(out,project,1.2);
    out.restore();
  }
}

function transfer(study, scope) {
  const output = [];
  const classRows = [];
  const decisions = [];
  for (const [year, areas] of Object.entries(study.transfer)) {
    const area = areas[scope];
    const ci = area.binary_spatial_interval?.interval95;
    const decision = area.screening_decision;
    const fails = decision.classes_failing_screen;
    const multi = area.methods.multi.paired_three_class;
    let explanation = fails.length ? '，优先核查' + fails.join('、') : '';
    const allTree = multi.pairs && multi.classes[2].prediction_n === multi.pairs;
    if (allTree) {
      explanation += '。多季模型把 ' + multi.pairs + ' 个共同样本全判为树木冠层，其中 Landsat 年度图有 ' +
        multi.classes[0].reference_n + ' 个背景、' + multi.classes[1].reference_n + ' 个低植被';
    }
    decisions.push(year + ' 年多季分类对照' + explanation);
    for (const [key, item] of Object.entries(area.methods)) {
      output.push([year, methods[key], area.eligible_landsat_cells, item.assigned_cells, item.missing_cells,
        item.unsupported_training_cells, item.abstained_cells, area.paired_cells, pct(item.paired_binary.agreement),
        ci?.[key]?.map(pct).join(' 至 ') || '—', pct(item.paired_three_class?.agreement),
        pct(item.correct_with_all_eligible_denominator)]);
      for (const row of (item.paired_three_class || item.paired_binary).classes) {
        classRows.push([year, methods[key], row.class, row.reference_n, row.prediction_n,
          pct(row.precision), pct(row.recall)]);
      }
    }
  }
  return '<p>' + decisions.map(esc).join('。') + '。</p>' +
    '<p class="remote-note">各类至少有 30 个参照像元和 30 个预测像元，查准率和查全率均达到 60%，即通过筛查。</p>' +
    table(['年份', '模型', '可比较地类像元', '已判定', '缺测', '缺少同类样本', '未定', '三法共同像元', '植被二类一致率',
      '二类空间区间', '宽类别一致率', '正确判定／可比较'], output) +
    '<details><summary>逐类查准与查全</summary>' + table(['年份', '模型', '类别', '参照样本',
      '制图样本', '查准', '查全'], classRows) + '</details>';
}

function spectral(study) {
  const contrast = study.summer_spectral_contrast;
  const labels = {red:'红光反射率', nir:'近红外反射率', ndvi:'NDVI'};
  return '<p class="remote-note">' + esc(contrast.dates.join(' 对 ')) + '。' + esc(contrast.interpretation) + '</p>' +
    table(['稳定背景类', '20 m 共同像元', '指标', '2021 均值', '2025 均值', '均值变化'],
      contrast.groups.flatMap(item => Object.entries(item.metrics || {}).map(([key, m]) =>
        [study.classes[item.group], item.paired_20m_pixels, labels[key], num(m.before_mean, 3),
          num(m.after_mean, 3), num(m.mean_difference, 3)])));
}

function phase(study, scope) {
  const matches = study.phase.comparisons.map(item => {
    const s = item.zones?.[scope];
    return [study.classes[item.group], item.before_date, item.calendar_after, item.after_date || '—',
      item.stage || '—', num(item.phase_gap, 3), pct(item.reference_common_share), item.status,
      num(s?.triple_ha), num(s?.calendar_change_pp), num(s?.phase_change_pp)];
  });
  const yearRows = Object.entries(study.phase.tracks).flatMap(([year, byClass]) =>
    Object.entries(byClass).map(([key, track]) => [year, study.classes[key], track.days.length,
      track.days.filter(item => item.cover_pct != null).length, track.peak_observation || '—',
      num(track.amplitude_pp), track.status]));
  const dates = Object.entries(study.phase.tracks).flatMap(([year, byClass]) =>
    Object.entries(byClass).flatMap(([key, track]) => track.days.map(item => [year, study.classes[key], item.date,
      item.valid_cells, pct(item.support_fraction), num(item.cover_pct), num(item.relative_phase, 3), item.stage || '—'])));
  return table(['参照类', '基期', '按日历', '按相位', '阶段', '相位差', '参照共同占比', '匹配状态',
    '分区三景共同 ha', '日历变化 pp', '相位变化 pp'], matches) +
    '<details><summary>各年植被生长阶段与观测次数</summary>' + table(['年', '参照类', '窗内景数', '有效景数',
      '高点观测', '振幅 pp', '状态'], yearRows) + '</details>' +
    '<details><summary>历次观测的绿度和生长阶段</summary>' + table(['年', '参照类', '日期', '有效像元',
      '参照有效占比', 'FCOVER 中位数 %', '相位', '阶段'], dates) + '</details>';
}

export async function mountPhenology(view, api, isCurrent) {
  view.innerHTML = '<p role="status">正在读取分类和物候结果…</p>';
  try {
    const study = await api(endpoint);
    if (!isCurrent()) return;
    const studyZones = {'near_mine':'矿区及邻近参照', 'west-28-5':'西端帮（28-5）',
      'west-conservation':'西端帮保护保育', 'east-end':'东端帮', 'south-w500-e3000':'南帮 W500–E3000',
      'service-yard':'服务厂保护保育'};
    view.innerHTML = `<h3>20 米植被分类图</h3>
      <div class="remote-tools"><label>年份和方法<select data-p="map"></select></label><a data-p="download" download>下载分类图（GeoTIFF）</a></div>
      <p class="remote-note" data-p="dates"></p>
      <canvas width="750" height="340" data-p="canvas" aria-label="20 米植被分类图"></canvas>
      <div class="remote-legend" data-p="legend"></div>
      <details><summary>各分区的类别面积与缺测面积</summary><section data-p="areas"></section></details>
      <h3>30 m 植被三分类</h3>
      <label>统计范围<select data-p="scope"></select></label><section data-p="transfer"></section>
      <details><summary>稳定地类的过境光谱差异</summary>${spectral(study)}</details>
      <h3>按植被生长阶段比较盖度</h3>
      <p class="remote-note">同日历时段与同生长阶段的盖度变化对照</p>
      <label>分区变化对照<select data-p="phase-scope"></select></label><section data-p="phase"></section>`;
    const at = name => view.querySelector('[data-p="' + name + '"]');
    const option = (id, label) => '<option value="' + esc(id) + '">' + esc(label) + '</option>';
    at('map').innerHTML = study.maps.map(item => option(item.id, item.year + ' · ' + methods[item.method])).join('');
    at('map').value = '2025_adaptive';
    const sites=regions.sites.length ? regions.sites.map(site=>site.id) :
      Object.keys(study.transfer['2025']).filter(id=>id!=='near_mine');
    const siteOptions=sites.map(id=>option(id,siteById(id)?.name || studyZones[id] || id)).join('');
    at('scope').innerHTML=siteOptions+option('near_mine',studyZones.near_mine);
    at('phase-scope').innerHTML=siteOptions;
    const selected=view.closest?.('.remote23')?.querySelector('[data-r="zone"]')?.value;
    const target=sites.includes(selected)?selected:'south-w500-e3000';
    for (const key of ['phase-scope','scope']) {
      at(key).value=target;
      zonePicker(at(key),{title:key==='scope'?'分类统计地块':'物候对照地块'});
    }
    const canvas=at('canvas');
    if(canvas.getContext)gridSwitch(at('map').closest('.remote-tools'),()=>canvas.paint?.());
    let token = 0;
    at('map').onchange = async () => {
      const nonce = ++token;
      const item = study.maps.find(entry => entry.id === at('map').value);
      const mapQuery = '?map_id=' + encodeURIComponent(item.id);
      at('download').href = endpoint + '/raster.tif' + mapQuery;
      at('download').download = item.id + '.tif';
      at('dates').textContent = '影像日期　' + item.dates.join('、');
      at('legend').innerHTML = Object.entries(study.classes).filter(([key]) => key !== '3' || item.method !== 'ndvi')
        .map(([key, label]) => '<span><i style="background:' + colors[key] + '"></i>' +
          (key === '2' && item.method === 'ndvi' ? '植被' : esc(label)) + '</span>').join('');
      const keys = Object.keys(study.classes).filter(key => key !== '3' || item.method !== 'ndvi');
      at('areas').innerHTML = table(['核心区', '范围 ha', ...keys.map(key => (
        key === '2' && item.method === 'ndvi' ? '植被' : study.classes[key]) + ' ha')],
        Object.entries(item.zones).map(([id, zone]) => [studyZones[id] || id, num(zone.area_ha),
          ...keys.map(key => num(zone.class_area_ha[key]))]));
      try {
        const map = await api(endpoint + '/map' + mapQuery);
        if (map && isCurrent() && nonce === token){
          canvas.paint=()=>draw(canvas,map);
          canvas.paint();
        }
      } catch (error) {
        if (isCurrent() && nonce === token) at('dates').textContent = error.message;
      }
    };
    at('scope').onchange = () => {
      if(canvas.dataset)canvas.dataset.selectedArea=at('scope').value;
      canvas.paint?.();
      if(!study.transfer['2025'][at('scope').value]){
        at('transfer').textContent='该地块提供局部盖度观测。三分类对照覆盖 5 个核心评估区。';
        return;
      }
      at('transfer').innerHTML = experiment(study,at('scope').value) +
      '<details><summary>2021 年与 2025 年分类对照</summary>'+transfer(study, at('scope').value)+'</details>'; };
    at('phase-scope').onchange = () => {
      const id=at('phase-scope').value;
      if(!study.transfer['2025'][id])at('phase').textContent='该地块的跨年同期盖度见局部观测。';
      else at('phase').innerHTML=phase(study,id);
    };
    view.addEventListener?.('engineering-zone',event=>{
      if(sites.includes(event.detail))for(const key of ['scope','phase-scope'])chooseZone(at(key),event.detail);
    });
    at('map').onchange();
    at('scope').onchange();
    at('phase-scope').onchange();
  } catch (error) {
    if (isCurrent()) view.textContent = error.message;
  }
}
