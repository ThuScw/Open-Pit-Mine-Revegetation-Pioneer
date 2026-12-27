"""Frozen-cohort transfer experiment. Target-year CLCD enters only the scoring callback."""
import csv
import hashlib
from pathlib import Path

import numpy as np
import rasterio
from scipy.spatial import cKDTree
from rasterio.warp import reproject, Resampling
from xilutian_assess import block_indices, spatial_holdouts, BLOCK_METRES, linear_scores, spectral_decisions


def south_atlas(path):
    """All panels use the same 604 cell centres, crop, palette and scale."""
    with rasterio.open(path) as src:
        raw=dict(zip(src.descriptions,src.read()))
    row,col=np.where(raw['south']==1)
    x,y=col-col.min(),row-row.min()
    w,h=x.max()+1,y.max()+1
    palette=['#acb8bb','#be7543','#94bc48','#11644f']
    files=[('balanced','本版三分类'),('radar','上一版雷达'),('multi','原多季分类'),
           ('coverage','查全优先'),('unweighted','校准前'),('radar_anchor','筛选树冠训练样本'),
           ('adaptive','结构近邻'),('grass','草灌训练修订'),('fused','历史地类辅助')]
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="850" viewBox="0 0 1200 850">',
         '<rect width="1200" height="850" rx="16" fill="#f1f5f2"/>',
         '<g font-family="Microsoft YaHei, sans-serif" fill="#123c35">',
         '<text x="30" y="43" font-size="25" font-weight="bold">南帮 · 2025 年地类对照</text>',
         f'<text x="1170" y="41" text-anchor="end" font-size="17">北向上 ↑　30 m 网格　{len(row)} 个固定像元</text>']
    for i,(name,label) in enumerate(files):
        left=20+i%3*394
        top=68+(i//3)*240
        values=raw[name][row,col]
        scale=min(334/w,135/h)
        svg.extend([f'<g transform="translate({left} {top})">',
                    '<rect width="372" height="224" fill="white" rx="12"/>',
                    f'<text x="18" y="31" font-size="19" font-weight="bold">{label}</text>',
                    f'<g transform="translate({(372-w*scale)/2} {116-h*scale/2}) scale({scale})" shape-rendering="crispEdges">'])
        for code,color in enumerate(palette):
            boxes=''.join(f'M{cx} {cy}h1v1h-1Z' for cx,cy in zip(x[values==code],y[values==code]))
            if boxes:
                svg.append(f'<path d="{boxes}" fill="{color}"/>')
        svg.append('</g>')
        for j,code in enumerate((1,2,3,0)):
            svg.append(f'<rect x="{20+88*j}" y="196" width="13" height="13" rx="3" fill="{palette[code]}"/>')
            svg.append(f'<text x="{40+88*j}" y="208" font-size="16">{(values==code).sum()}</text>')
        svg.append('</g>')
    svg.append('<g transform="translate(0 240)">')
    for j,(code,name) in enumerate([(1,'背景'),(2,'低植被 / 草灌代理'),(3,'树冠'),(0,'未定 / 参照不足')]):
        svg.append(f'<rect x="{30+245*j}" y="568" width="16" height="16" rx="3" fill="{palette[code]}"/>')
        svg.append(f'<text x="{54+245*j}" y="582" font-size="17">{name}</text>')
    svg.append('<text x="1170" y="582" font-size="16" text-anchor="end">南帮固定样本 · 各类像元数</text></g></g></svg>')
    path.with_suffix('.svg').write_text(''.join(svg),encoding='utf8')


def adapt(grid, data, references, io_path):
    ref = references['groups']
    support = {y:np.isfinite(d['multi']).all(axis=-1) for y,d in data.items()}
    training = support[2021] & (ref>0) & np.isfinite(data[2021]['ndvi'])
    labels = ref[training]
    # No coordinates, labels or target-year reference products in the predictor.
    structure = np.stack([np.log1p(np.maximum(references['height'],0)),
                          references['tall_share']],axis=-1)
    valid = references['structure_valid']
    structures = np.where(valid[...,None],structure,0)
    bx, by, _, _ = block_indices(grid, BLOCK_METRES)
    maps = {y: {k:np.zeros(grid.shape, 'uint8') for k in ('shift','structure','adaptive','grass')} for y in data}
    # Sensitivity run: replace a WorldCover label by the historical grass/shrub proxy
    # only where 2021 IO, greenness and independently derived short structure agree.
    grass = np.zeros(grid.shape,'float32')
    with rasterio.open(io_path) as src:
        reproject((src.read(1)==11).astype('float32'),grass,src_transform=src.transform,src_crs=src.crs,
                  dst_transform=grid.affine,dst_crs=grid.crs,resampling=Resampling.average)
    relabel = (grass>=.75) & valid & (references['height']<1) & (data[2021]['ndvi']>=.35)
    alternate = np.where(relabel[training],2,labels)
    diagnostic = {'training':np.bincount(labels,minlength=4)[1:].tolist(),'paired_medians':{}}
    diagnostic['grass_training']=np.bincount(alternate,minlength=4)[1:].tolist()
    diagnostic['relabelled_from']=np.bincount(labels[alternate!=labels],minlength=4)[1:].tolist()
    for c in (1,2,3):
        common = training & support[2025] & (ref==c)
        diagnostic['paired_medians'][c] = {y:np.median(d['multi'][common],axis=0).round(5).tolist()
                                             for y,d in data.items()}
    # Paired, out-of-block median shifts remove a scene-wide additive seasonal bias.
    # This is a transductive correction and may also remove real broad-area change.
    base = data[2021]['multi'][training]
    hist = structures[training]
    delta = data[2025]['multi'][training] - base
    overlap = support[2025][training]
    for key,train,_ in spatial_holdouts(grid,training,support[2021]|support[2025]):
        x,y = map(int,key.split('_'))
        held = (bx==x)&(by==y)
        offset = np.median(delta[train & overlap],axis=0)
        # Local class boundaries, with empirical frequencies instead of a single pooled covariance.
        train_x = np.column_stack((base[train],hist[train]))
        scale = np.maximum(train_x.std(axis=0),1e-6)
        tree = cKDTree(train_x/scale)
        train_y = labels[train]
        for yr,d in data.items():
            select = held & support[yr]
            if not select.any():
                continue
            if min(np.bincount(labels[train], minlength=4)[1:]) < 25:
                raise ValueError('Not enough samples for the held-out block')
            values = d['multi'][select] - (offset if yr==2025 else 0.)
            shift = linear_scores(base[train], labels[train], values)
            scores = linear_scores(np.column_stack((base[train],hist[train])), labels[train],
                                   np.column_stack((values,structures[select])))
            scores[~valid[select]] = shift[~valid[select]]
            for name,prob in [('shift',shift),('structure',scores)]:
                maps[yr][name][select] = spectral_decisions(prob,d['brightness'][select])
            _,idx = tree.query(np.column_stack((values,structures[select]))/scale, k=31)
            votes = np.column_stack([(train_y[idx]==i).sum(axis=1) for i in (1,2,3)])
            picks = votes.argmax(axis=1)+1
            picks[~valid[select]] = 1+shift[~valid[select]].argmax(axis=1)
            maps[yr]['adaptive'][select] = picks
            revised=alternate[train][idx]
            grass_votes=np.column_stack([(revised==i).sum(axis=1) for i in (1,2,3)])
            maps[yr]['grass'][select]=grass_votes.argmax(axis=1)+1
    return maps, diagnostic


def south_table(output):
    """Focused review sheet, derived solely from the released maps and audit flags."""
    with (output/'transfer_2025.csv').open(encoding='utf-8-sig') as f:
        rows=[row for row in csv.DictReader(f) if row['south']=='1']
    if len(rows)!=604:
        raise ValueError('South export cohort changed')
    path=output/'south_604.csv'
    keys=('balanced','coverage','unweighted','radar','multi','sar_only','radar_anchor','radar_mix','adaptive','fused','grass')
    labels=['未定','背景','低植被','树冠']
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['行','列','投影东坐标 m','投影北坐标 m','本版三分类','查全优先','校准前','上一版雷达','原多季','单用雷达',
                         '筛选树冠样本','等权组合','结构近邻','历史辅助','草灌修订','雷达有效日','本版得分差 pp',
                         '四种模型中同类票数','优先核查','核查依据','上一版训练方案敏感','CLCD 2025','IO 2025',
                         'L30 夏季有效日','L30 夏季 NDVI 约值'])
        for r in sorted(rows,key=lambda row:(-int(row['balanced_review']),int(row['balanced_margin_pct']))):
            names=[labels[int(r[k])] for k in keys]
            clcd={'8':'不透水面','2':'林地'}.get(r['clcd_raw'],labels[int(r['reference'])])
            io=['纯度不足','背景','草灌地','树木'][int(r['io_2025'])]
            code=int(r['l30_ndvi_plus100'])
            flags=int(r['review_flags'])
            reason='、'.join(name for bit,name in [(1,'得分接近'),(2,'模型分歧'),(4,'背景高绿度'),(8,'观测缺失')] if flags & bit)
            writer.writerow([r['row'],r['col'],r['x_m'],r['y_m'],*names,r['radar_n'],r['balanced_margin_pct'],
                             r['balanced_votes'],'是' if flags else '否',reason,
                             '是' if r['radar']!=r['radar_anchor'] else '否',clcd,io,r['l30_summer_n'],
                             (code-100)/100 if code!=255 else ''])
    return path


def evaluate(root, output, archive, design, grid, data, refs, products, api):
    maps, diag = adapt(grid,data,refs,root/'data/coverage/io2021.tif')
    def metrics(truth, pred, mask):
        # Explicit fourth column for uncertain/missing estimates, never remove a test cell.
        matrix = np.array([[int((mask & (truth==i) & (pred==j)).sum()) for j in (1,2,3)] for i in (1,2,3)])
        omitted = [int((mask & (truth==i) & ~np.isin(pred,[1,2,3])).sum()) for i in (1,2,3)]
        result = api.score_metrics(matrix)
        n = int(mask.sum())
        assert matrix.sum()+sum(omitted)==n
        result.update(abstained=omitted,pairs=n,agreement=api.number(matrix.trace()/n) if n else None)
        result.pop('disagreement')
        for i,c in enumerate(result['classes']):
            c['reference_n']+=omitted[i]
            count = c['reference_n']
            c['recall'] = api.number(matrix[i,i]/count) if count else None
            c['f1'] = api.number(2*matrix[i,i]/(count+c['prediction_n'])) if count else None
        return result

    wc = refs['groups']
    mask = (wc>0)&(products[2021]['multi']>0)
    diag['worldcover_2021'] = {k:metrics(wc,p,mask) for k,p in
                             {'multi':products[2021]['multi'],**maps[2021]}.items()}
    decided = mask & (products[2021]['multi']<=3)
    diag['worldcover_decided'] = {k:metrics(wc,p,decided) for k,p in
                                 {'multi':products[2021]['multi'],'adaptive':maps[2021]['adaptive'],'grass':maps[2021]['grass']}.items()}
    diag['scopes'] = {}
    path = output/'transfer_2025.tif'
    table = output/'transfer_2025.csv'
    older = []
    for yr in (2023,2024):
        with rasterio.open(root/'data/remote23'/f'clcd{yr}.tif') as src:
            older.append((api.groups(src.read(1,masked=True).filled(0),api.CLCD_CLASSES),src.transform,src.crs))
    layers = {}
    def audit(scope,profile,eligible,shared,truth,models):
        def average(values):
            dst = np.zeros(truth.shape,'float32')
            reproject(values.astype('float32'),dst,src_transform=grid.affine,src_crs=grid.crs,
                      dst_transform=profile['transform'],dst_crs=profile['crs'],resampling=Resampling.average,
                      src_nodata=np.nan)
            return dst
        if not layers:
            for past,tr,crs in older:
                if tr!=profile['transform'] or crs!=profile['crs'] or past.shape!=truth.shape:
                    raise ValueError('CLCD grids differ')
            previous, prior = [a[0] for a in older]
            layers.update(reference=truth,multi=models['multi'],summer=models['summer'],prior=prior)
            # Secondary source for the low-vegetation proxy, evaluated independently of CLCD.
            with rasterio.open(root/'data/coverage/io2025.tif') as src:
                io = src.read(1)
                shares=[]
                for keys in [(7,8),(11,),(2,)]:
                    part = np.zeros_like(truth,dtype='float32')
                    reproject(np.isin(io,keys).astype('float32'),part,src_transform=src.transform,src_crs=src.crs,
                              dst_transform=profile['transform'],dst_crs=profile['crs'],resampling=Resampling.average)
                    shares.append(part)
                shares=np.stack(shares)
                layers['io_2025']=np.where(shares.max(axis=0)>=.75,shares.argmax(axis=0)+1,0)
            for name,values in maps[2025].items():
                shares = np.stack([average(values==k) for k in (1,2,3)])
                support = shares.sum(axis=0)
                layers[name] = np.where(support>=.8,shares.argmax(axis=0)+1,0)
                layers[name+'_strict'] = np.where(shares.max(axis=0)>=.75,layers[name],0)
            # Annual land cover and present-day greenness are different estimands. Only the
            # annual reconciliation layer can use persistence, and it exposes disagreements.
            h = average(refs['height'])
            ndvi = average(data[2025]['ndvi'])
            stable = (previous==prior)&(prior>0)
            supported = (average(refs['structure_valid'])>=.8) & (average(maps[2025]['adaptive']>0)>=.8)
            plausible = ((prior==1)&(h<1)) | ((prior==3)&(ndvi>=.4)) | ((prior==2)&(ndvi>=.2)&(h<5))
            adopt = stable & supported & plausible
            layers['fused'] = np.where(adopt,prior,layers['adaptive'])
            layers['conflict'] = (adopt & (layers['adaptive']!=prior)) | ((layers['fused']==1)&(ndvi>=.6))
            layers['used_prior'] = adopt
            layers['frozen'] = shared.copy()
            layers['south'] = np.zeros_like(shared)
        if scope=='south-w500-e3000':
            layers['south'] = shared
        result = {name:metrics(truth,layers[name],shared)
                  for name in ('multi','summer','shift','structure','adaptive','adaptive_strict','grass','prior','fused')}
        result['mask_sha256'] = hashlib.sha256(shared.astype('uint8').tobytes()).hexdigest()
        result['conflicts'] = int((shared & layers['conflict']).sum())
        result['prior_used'] = int((shared & layers['used_prior']).sum())
        comparable = shared & (layers['io_2025']>0)
        result['io_2025'] = {k:metrics(layers['io_2025'],layers[k],comparable)
                             for k in ('multi','adaptive','grass','fused')}
        if scope=='south-w500-e3000':
            from radar_transfer import predict
            from south_diagnosis import diagnose, screening_notes
            # Only geography and the frozen mask cross this interface. No optical
            # products, truth vectors, disagreement masks or evaluation statistics.
            predicted,meta=predict(output,shared,profile)
            layers.update(predicted)
            result['balanced_model']=meta.pop('v2')
            result['radar_model']=meta
            result['diagnosis']=diagnose(root,output,profile,layers)
            result['diagnosis']['notes']=screening_notes(result['diagnosis'])
            for key in ('sar_only','radar','radar_anchor','radar_mix','balanced','coverage','unweighted'):
                result[key]=metrics(truth,layers[key],shared)
                result['io_2025'][key]=metrics(layers['io_2025'],layers[key],comparable)
                result[key]['all_predictions']=np.bincount(layers[key][shared],minlength=4).tolist()
            result['io_unknown']=int((shared & ~comparable).sum())
        result['summer_ndvi_by_class'] = {}
        ndvi = average(data[2025]['ndvi'])
        for i in (1,2,3):
            v = ndvi[shared & (truth==i)]
            result['summer_ndvi_by_class'][i] = api.number(np.median(v)) if v.size else None
        diag['scopes'][scope] = result

    api.transfer(products[2025],grid,archive.landsat[2025],design,api.grid_geometry(grid,1),audit=audit)
    with rasterio.open(archive.landsat[2025]) as ref:
        profile = ref.profile.copy()
    profile.update(count=len(layers),dtype='uint8',nodata=None,compress='deflate')
    with rasterio.open(path,'w',**profile) as ds:
        for i,(name,v) in enumerate(layers.items(),1):
            ds.write(v.astype('uint8'),i)
            ds.set_band_description(i,name)
    with table.open('w',encoding='utf-8-sig',newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['row','col','x_m','y_m',*layers])
        for row,col in zip(*np.where(layers['frozen'])):
            x,y = profile['transform']*(col+.5,row+.5)
            writer.writerow([row,col,round(x,3),round(y,3),*[int(v[row,col]) for v in layers.values()]])
    south_atlas(path)
    diag['files'] = {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in (table,path,path.with_suffix('.svg'),south_table(output))}
    diag['bands'] = list(layers)
    diag['features']=['MSAVI2','NIRv','NDRE','BSI','MSAVI2 夏−春','NIRv 夏−春','MSAVI2 夏−秋','NIRv 夏−秋']
    diag['parameters']=dict(neighbours=31,stable_years=[2023,2024],height_limits_m=[1,5],
                            ndvi_low=.2, ndvi_tree=.4, conflict_ndvi=.6, io_support=.75)
    return maps,diag
