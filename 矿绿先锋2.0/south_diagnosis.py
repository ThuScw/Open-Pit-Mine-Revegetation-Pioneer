"""Post-prediction comparisons. No metrics or reference data flow into radar_transfer."""
import hashlib
import json
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling


def screening_notes(d):
    """One source for the web, report, and downloadable evidence."""
    s=d['signal']['impervious']
    shifts=list(d['shift'].values())
    history={int(k):v for k,v in d['history'].items()}
    purity={int(k):v for k,v in d['purity'].items()}
    cross=d['cross']
    return [
        ['核对结果',f"两图在 {d['comparable']} 个位置都有分类，{d['matches']} 个同类。"
         f"IO 标作草灌的像元中，CLCD 将 {cross[0][1]} 个标为不透水面、{cross[2][1]} 个标为林地。"],
        ['分类口径',"CLCD 按年划分林地、灌草和不透水面等地类。IO 将草地和灌丛合并，"
         "树木类强调成片的高大植被。"],
        ['位置核对',f"将网格向四个方向各移 30 米，草灌仍有 {min(shifts)} 至 {max(shifts)} 个。"
         f"将像元内主类占比门槛从 75% 提到 90%，草灌仍有 {purity[2025][2]} 个。"],
        ['历年记录',f"CLCD 标为不透水面的 {s['n']} 个位置中，{history[2018][0]} 个在 2018 年已有这一标记。"
         f"这组位置的 2025 年夏季 Landsat NDVI 中位数为 {s['ndvi']}，"
         f"其中 {s['repeated']} 个位置有至少两次有效观测。"],
        ['待核查',"道路与草木可能落在同一像元里，地表复绿后年度地类也可能沿用早年的标记。"
         "对照历年影像和同期样方，可分辨硬化地面、草灌和乔木。"],
        ['评估影响',"两张年度图对林地和草灌的划分差异大。简报按两期共同观测区计算绿色植被盖度变化，"
         "按分歧位置安排抽查。树冠面积和群落构成由样方与树高调查核定。"]
    ]


def transition(layers):
    """Same 2025 footprint, two models. This is a method change, not land-cover change."""
    mask=layers['south'].astype(bool)
    old=layers['radar'][mask].astype(int)
    new=layers['balanced'][mask].astype(int)
    return np.bincount(4*old+new,minlength=16).reshape(4,4).tolist()


def diagnose(root, output, profile, layers):
    mask=layers['south'].astype(bool)
    truth=layers['reference']
    io=layers['io_2025']
    def average(values,ds,off=(0,0)):
        return reproject(values.astype('float32'),np.full(mask.shape,np.nan,'float32'),
                         src_transform=ds.transform,src_crs=ds.crs,src_nodata=np.nan,
                         dst_transform=profile['transform']*rasterio.Affine.translation(*off),
                         dst_crs=profile['crs'],dst_nodata=np.nan,resampling=Resampling.average)[0]

    def count(v):
        return int(np.count_nonzero(mask & v))

    def pct(v):
        return np.where(mask & np.isfinite(v),np.rint(100*np.clip(v,0,1)),255).astype('uint8')

    def med(v,scope):
        w=v[mask & scope & np.isfinite(v)]
        return round(float(np.median(w)),4) if w.size else None

    counts={}
    for y in range(2018,2026):
        with rasterio.open(root/'data/remote23'/f'clcd{y}.tif') as ds:
            if ds.transform!=profile['transform'] or ds.crs!=profile['crs'] or ds.shape!=mask.shape:
                raise ValueError('Unexpected annual CLCD grid')
            raw=ds.read(1,masked=True).filled(0)
            counts[y]=[count((truth==1)&(raw==8)),count(raw==2),count(raw==1)]
            if y==2025:
                layers['clcd_raw']=np.where(mask,raw,0)
    shifts={}
    purity={}
    for y in (2021,2025):
        with rasterio.open(root/'data/coverage'/f'io{y}.tif') as ds:
            raw=ds.read(1,masked=True).filled(0)
            grass=average(raw==11,ds)
            purity[y]=[count(grass>=q) for q in (.5,.75,.90,.99)]
            if y==2025:
                layers['io_grass_pct']=pct(grass)
                for off in ((1,0),(-1,0),(0,1),(0,-1)):
                    shifts[str(off)]=count(average(raw==11,ds,off)>=.75)
    with rasterio.open(root/'data/coverage/summer_2025.tif') as ds:
        fc=ds.read(1,masked=True).filled(np.nan)
        cover=average(fc,ds)
        cover[~(average(np.isfinite(fc),ds)>=.8)]=np.nan
    layers['summer_cover_pct']=pct(cover/100)
    meta=json.loads((output/'summer_l30_check.json').read_text(encoding='utf8'))
    path=output/'summer_l30_check.npz'
    if (meta['grid']!=list(profile['transform'])[:6] or profile['crs']!=meta['crs'] or
        hashlib.sha256(path.read_bytes()).hexdigest()!=meta['sha256'] or
        hashlib.sha256((root/'data/coverage/passes.json').read_bytes()).hexdigest()!=meta['inventory']):
        raise ValueError('Rebuild tools/build_signal.py after updating the inventory or grid')
    with np.load(path,allow_pickle=False) as values:
        signal,n=values['ndvi'],values['n']
    layers['l30_summer_n']=np.where(mask,n,0)
    # Encode [-1,1] into [0,200] with 255 for missing.
    layers['l30_ndvi_plus100']=np.where(mask & np.isfinite(signal),
                                        np.rint(100+100*signal),255).astype('uint8')
    layers['product_disagree']=np.where(mask & (io>0),io!=truth,255).astype('uint8')
    layers['radar_review']=np.where(mask,((layers['radar_margin_pct']<15) |
        ((layers['radar']==1)&(signal>=.5)) | (layers['radar']==0)),0)
    summary={}
    pred=layers['balanced']
    classified=mask & (pred>0)
    flags=np.zeros(mask.shape,'uint8')
    flags[classified & (layers['balanced_margin_pct']<15)] |= 1
    flags[classified & (layers['balanced_votes']<=2)] |= 2
    flags[mask & (pred==1) & (signal>=.5)] |= 4
    flags[mask & (pred==0)] |= 8
    layers['review_flags']=flags
    layers['balanced_review']=flags>0
    for label,scope in [('impervious',truth==1),('forest',truth==3),('radar_background',layers['radar']==1),('new_background',pred==1)]:
        summary[label]=dict(n=count(scope),ndvi=med(signal,scope),ndvi_observed=count(scope&(n>0)),
            high=count(scope&(signal>=.5)),repeated=count(scope&(n>=2)),
            repeated_high=count(scope&(n>=2)&(signal>=.5)),cover=med(cover,scope),
            cover_n=count(scope&np.isfinite(cover)))
    return dict(transition=transition(layers),
                cross=[[count((truth==i)&(io==j)) for j in (1,2,3,0)] for i in (1,2,3)],
                raw={int(k):count(layers['clcd_raw']==k) for k in np.unique(layers['clcd_raw'][mask])},
                comparable=count(io>0),matches=count(io==truth),shift=shifts,history=counts,purity=purity,
                signal=summary,review=count(flags>0),previous_review=count(layers['radar_review']),
                reasons=[count((flags&bit)>0) for bit in (1,2,4,8)],ndvi_sha256=meta['sha256'])
