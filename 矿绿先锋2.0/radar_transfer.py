"""Optical products are withheld from 2025 inference. Only South is a transfer test."""
import hashlib
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import reproject,Resampling
from scipy.ndimage import distance_transform_edt
from xilutian_assess import linear_scores

MASK_SHA = '372ce5bfcb05a4a23d130c4ae717d4637fa260cc67d6210e7d32629b065a1ae0'
SEED = 105
N_TREES = 36


def forest(x, y, test):
    """V1 replay on the complete frozen query only. For inference use south_model.fit_forest."""
    rng=np.random.default_rng(SEED)
    idx=[np.flatnonzero(y==c) for c in (1,2,3)]
    n=min(map(len,idx))
    if n<50:
        raise ValueError('Insufficient development data')
    # Quantile bins bound the split-search cost; evaluate a random subspace per node.
    edges=np.quantile(x,np.arange(1,32)/32,axis=0)
    def encode(v):
        return np.stack([np.searchsorted(e,col) for e,col in zip(edges.T,v.T)],axis=1)
    a,b=encode(x),encode(test)
    scores=np.zeros((len(test),3))
    classes=y.astype(int)-1
    width=max(2,int(np.sqrt(x.shape[1])))
    def split(rows,query,depth):
        if len(query)==0:
            return
        yy=classes[rows]
        counts=np.bincount(yy,minlength=3)
        if depth<10 and len(rows)>=32 and counts.max()<.98*len(rows):
            columns=rng.choice(x.shape[1],size=width,replace=False)
            counts3=a[np.ix_(rows,columns)]*3 + yy[:,None] + 96*np.arange(width)
            left=np.bincount(counts3.ravel(),minlength=width*96).reshape(width,32,3).cumsum(axis=1)
            right=counts-left
            nl=left.sum(axis=2)
            nr=len(rows)-nl
            gain=(left**2).sum(axis=2)/np.maximum(nl,1)+(right**2).sum(axis=2)/np.maximum(nr,1)
            gain[(nl<12)|(nr<12)]=-1
            c,t=np.unravel_index(gain.argmax(),gain.shape)
            if gain[c,t]>0:
                col=columns[c]
                f=a[rows,col]<=t
                g=b[query,col]<=t
                split(rows[f],query[g],depth+1)
                split(rows[~f],query[~g],depth+1)
                return
        scores[query]+=(counts+1)/(len(rows)+3)
    for _ in range(N_TREES):
        selected=np.concatenate([rng.choice(v,min(n,1800),replace=True) for v in idx])
        split(selected,np.arange(len(test)),0)
    return scores/N_TREES


def folds(mask):
    rows,cols=np.indices(mask.shape)
    cells=(rows//20+2*(cols//20))%4
    for k in range(4):
        test=(cells==k)&mask
        # 5 x 5 contextual features have radius two. Leave a gap of five cells.
        train=mask & (distance_transform_edt(cells!=k)>5)
        yield train,test


def performance(truth,pred):
    matrix=np.bincount((truth.astype(int)-1)*3+pred.astype(int)-1,minlength=9).reshape(3,3)
    f1=2*matrix.diagonal()/np.maximum(1,matrix.sum(0)+matrix.sum(1))
    return dict(matrix=matrix.tolist(), f1=f1.round(4).tolist(),macro_f1=round(float(f1.mean()),5),
                min_f1=round(float(f1.min()),5))


def anchor_trees(x,y,test):
    # Never relabel 2021 trees as grass. In this sensitivity model require some
    # historical structure for the tree training examples; keep other labels.
    reliable=(y!=3)|(x[:,-2]>=.5)|(x[:,-1]>=.05)
    return forest(x[reliable],y[reliable],test)


def select_model(base,labels,external,structure):
    """No target-year arguments and no target/south observations in model selection."""
    train=external & (labels>0) & np.isfinite(base).all(axis=-1) & np.isfinite(structure).all(axis=-1)
    names=('linear','forest','structural','blend','anchor','consensus')
    dev={k:np.zeros(train.shape,'uint8') for k in names}
    sizes=[]
    for fit,held in folds(train):
        x,y,test=base[fit],labels[fit],base[held]
        sizes.append([int(fit.sum()),int(held.sum())])
        lin=linear_scores(x,y,test)
        rf=forest(x,y,test)
        xh,zh=np.column_stack((x,structure[fit])),np.column_stack((test,structure[held]))
        tree=forest(xh,y,zh)
        anchor=anchor_trees(xh,y,zh)
        for k,v in zip(names,(lin,rf,tree,(tree+rf)/2,anchor,(tree+anchor)/2)):
            dev[k][held]=v.argmax(axis=1)+1
    results={k:performance(labels[train],v[train]) for k,v in dev.items()}
    winner=max(names,key=lambda k:(results[k]['min_f1'],results[k]['macro_f1']))
    meta=dict(training=np.bincount(labels[train],minlength=4)[1:].tolist(),folds=sizes,dev=results,
              selected=winner,trees=N_TREES,seed=SEED)
    return train,meta


def height_grid(path_height,profile,shape):
    with rasterio.open(path_height) as canopy:
        def project(b):
            return reproject(canopy.read(b,masked=True).astype('float32').filled(np.nan),
                             np.full(shape,np.nan,'float32'),src_crs=canopy.crs,
                             src_transform=canopy.transform,src_nodata=np.nan,dst_nodata=np.nan,
                             dst_crs=profile['crs'],dst_transform=profile['transform'],
                             resampling=Resampling.average)[0]
        structure=np.stack([project(1),project(2)],axis=-1)
        structure[~(project(3)>=.8)]=np.nan
        return structure


def predict(path,mask,profile):
    if hashlib.sha256(mask.astype('uint8').tobytes()).hexdigest()!=MASK_SHA:
        raise ValueError('South test set changed')
    src=json.loads((path/'radar_sources.json').read_text(encoding='utf8'))
    if (src['grid']!=list(profile['transform'])[:6] or
        profile['crs']!=src['crs'] or src['orbit']!=105 or
        hashlib.sha256((path/'radar_features.npz').read_bytes()).hexdigest()!=src['sha256']):
        raise ValueError('Unexpected radar inputs or grid')
    with np.load(path/'radar_features.npz',allow_pickle=False) as r:
        base,target,labels,ext=(r[k] for k in ['x2021','x2025','labels','external'])
        if (mask&~r['area']).any() or (labels[~ext]!=0).any() or (mask&ext).any():
            raise ValueError('Spatial exclusion failed')
        valid_dates=r['n2025']
    path_height=path.parents[1]/"xilutian21/canopy_structure.tif"
    structure=height_grid(path_height,profile,mask.shape)
    train,meta=select_model(base,labels,ext,structure)
    meta['structure_sha256']=hashlib.sha256(path_height.read_bytes()).hexdigest()
    # Correct scene-level shifts in matched seasonal backscatter using only
    # unlabelled off-site cells. No reference classes or test cells needed.
    offsite=ext & np.isfinite(base).all(axis=-1)&np.isfinite(target).all(axis=-1)
    offset=np.median(target[offsite]-base[offsite],axis=0)
    good=mask & np.isfinite(target).all(axis=-1) & np.isfinite(structure).all(axis=-1)
    x,y,z=base[train],labels[train],target[good]-offset
    pred=np.zeros(mask.shape,'uint8')
    margin=np.zeros(mask.shape,'uint8')
    plain=np.zeros_like(pred)
    if good.any():
        rf=forest(x,y,z)
        xh,zh=np.column_stack((x,structure[train])),np.column_stack((z,structure[good]))
        tree=forest(xh,y,zh)
        anchor=anchor_trees(xh,y,zh)
        plain[good]=rf.argmax(axis=1)+1
        v=dict(linear=linear_scores(x,y,z),forest=rf,structural=tree,blend=(tree+rf)/2,
               anchor=anchor,consensus=(tree+anchor)/2)[meta['selected']]
        meta['anchor_disagreement']=int((anchor.argmax(1)!=tree.argmax(1)).sum())
        pred[good]=v.argmax(axis=1)+1
        ordered=np.sort(v,axis=1)
        margin[good]=np.rint(100*(ordered[:,-1]-ordered[:,-2])).astype('uint8')
    meta.update(pairs=src['pairs'],dates={y:len({row['date'] for row in src['scenes'] if row['date'].startswith(y)})
                                      for y in ['2021','2025']},
                orbit=src['orbit'], features=src['features'],offset=offset.round(4).tolist(),
                offsite=int(offsite.sum()), n_features=x.shape[1],min_dates=int(valid_dates[mask].min()),
                prediction_counts=np.bincount(pred[mask],minlength=4).tolist(),
                low_margin=int((good & (margin<15)).sum()),sha256=src['sha256'])
    alternative=np.zeros_like(pred)
    consensus=np.zeros_like(pred)
    if good.any():
        alternative[good]=anchor.argmax(axis=1)+1
        consensus[good]=(tree+anchor).argmax(axis=1)+1
    from south_model import estimate
    balanced,meta['v2']=estimate(path,base,target,labels,ext,structure,mask)
    return dict(sar_only=plain,radar_anchor=alternative,radar_mix=consensus,radar=pred,radar_margin_pct=margin,
                radar_n=np.where(mask,valid_dates,0),**balanced),meta


if __name__=='__main__':
    path=Path(__file__).resolve().parent/'data/remote23/phenology'
    with rasterio.open(path/'transfer_2025.tif') as ds:
        south=ds.read(ds.descriptions.index('south')+1)==1
        maps,meta=predict(path,south,ds.profile)
    print(json.dumps(meta,indent=1))
