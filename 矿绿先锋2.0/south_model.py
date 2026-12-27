"""South transfer v2. Selection uses 2021 exterior blocks only; no optical audit labels."""
from pathlib import Path
import hashlib
import json

import numpy as np
from scipy.ndimage import distance_transform_edt
from radar_transfer import performance, MASK_SHA

SEED=250105
TREES=48
BINS=32
CANDIDATES=('original','texture','slope','stages','ensemble')
DEPTH=11
LEAF=10


def encode(x,edges):
    return np.stack([np.searchsorted(edge,col) for edge,col in zip(edges.T,x.T)],axis=1)


def fit_forest(x,labels,n_trees=TREES,seed=SEED):
    """Fit all nodes before inference; the query set cannot affect train-time RNG."""
    rng=np.random.default_rng(seed)
    n_classes=int(labels.max())
    groups=[np.flatnonzero(labels==k) for k in range(1,n_classes+1)]
    if min(map(len,groups))<30 or not np.isfinite(x).all():
        raise ValueError('Insufficient complete training rows')
    cuts=np.quantile(x,np.arange(1,BINS)/BINS,axis=0)
    train=encode(x,cuts)
    width=int(np.sqrt(x.shape[1]))
    trees=[]
    for _ in range(n_trees):
        # Oversample neither sparse nor common classes in a tree.
        n=min(1600,min(map(len,groups)))
        rows=np.concatenate([rng.choice(idx,n,replace=True) for idx in groups])
        nodes=np.zeros(len(rows),dtype=int)
        count=1
        levels=[]
        for depth in range(DEPTH+1):
            y=labels[rows].astype(int)-1
            hist=np.bincount(nodes*n_classes+y,minlength=count*n_classes).reshape(count,n_classes)
            leaf=(hist+1)/(hist.sum(1,keepdims=True)+n_classes)
            if depth==DEPTH or len(rows)<2*LEAF:
                levels.append((leaf,None,None,None))
                break
            # Vectorized histogram split search across all nodes at the same depth.
            features=np.argpartition(rng.random((count,x.shape[1])),width,axis=1)[:,:width]
            values=train[rows[:,None],features[nodes]]
            offsets=(nodes[:,None]*width+np.arange(width))*BINS
            keys=(values+offsets)*n_classes+y[:,None]
            bins=np.bincount(keys.ravel(),minlength=count*width*BINS*n_classes)
            left=bins.reshape(count,width,BINS,n_classes).cumsum(axis=2)
            right=hist[:,None,None,:]-left
            nl=left.sum(-1)
            nr=right.sum(-1)
            score=(left**2).sum(-1)/np.maximum(nl,1)+(right**2).sum(-1)/np.maximum(nr,1)
            score[(nl<LEAF)|(nr<LEAF)]=-1
            best=score.reshape(count,-1).argmax(axis=1)
            feature=features[np.arange(count),best//BINS]
            cut=best%BINS
            split=(score.reshape(count,-1).max(1)>0)&(hist.max(1)<.98*hist.sum(1))
            if not split.any():
                levels.append((leaf,None,None,None))
                break
            nxt=np.where(split,2*(np.cumsum(split)-1),-1)
            levels.append((leaf,feature,cut,nxt))
            keep=split[nodes]
            nodes=nodes[keep]
            rows=rows[keep]
            nodes=nxt[nodes]+(train[rows,feature[nodes]]>cut[nodes])
            count=int(2*split.sum())
        trees.append(levels)
    return cuts,trees


def scores(model,z):
    cuts,trees=model
    data=encode(z,cuts)
    out=np.zeros((len(z),trees[0][0][0].shape[1]))
    for levels in trees:
        idx=np.arange(len(z))
        nodes=np.zeros(len(z),dtype=int)
        for leaf,feature,cut,nxt in levels:
            if nxt is None:
                out[idx]+=leaf[nodes]
                break
            keep=nxt[nodes]>=0
            out[idx[~keep]]+=leaf[nodes[~keep]]
            idx,nodes=idx[keep],nodes[keep]
            if not len(idx):
                break
            nodes=nxt[nodes]+(data[idx,feature[nodes]]>cut[nodes])
    return out/len(trees)


def trials(groups,y,queries):
    ans={}
    for i,k in enumerate(('original','texture','slope')):
        ans[k]=scores(fit_forest(groups[k],y,seed=SEED+i),queries[k])
    # Separate background detection from the less separable herbaceous/woody boundary.
    x=groups['slope']
    z=queries['slope']
    gate=scores(fit_forest(x,1+(y>1).astype(int),seed=SEED+3),z)
    veg=y>1
    kind=scores(fit_forest(x[veg],y[veg]-1,seed=SEED+4),z)
    # Restore equal per-class prior odds after binary fitting.
    joint=np.column_stack([gate[:,0],2*gate[:,1:]*kind])
    ans['stages']=joint/joint.sum(1,keepdims=True)
    ans['ensemble']=np.mean([ans[k] for k in ('texture','slope','stages')],axis=0)
    return ans


def objective(truth,est):
    d=performance(truth,est)
    matrix=np.array(d['matrix'])
    recall=matrix.diagonal()/np.maximum(matrix.sum(1),1)
    d['recall']=recall.round(4).tolist()
    d['criterion']=round(float((d['macro_f1']+d['min_f1']+recall.min())/3),6)
    return d


def choose(truth,probs):
    """Calibrate relative vote weights on out-of-fold development predictions."""
    options=[]
    for name,p in probs.items():
        for bg in (.8,1.,1.2):
            for low in (.8,1.,1.2,1.4):
                weights=[bg,low,1.]
                result=objective(truth,1+(p*weights).argmax(axis=1))
                options.append((name,weights,result))
    standard=max(options,key=lambda row:(row[2]['criterion'],row[2]['macro_f1'],-sum(abs(w-1) for w in row[1])))
    coverage=max(options,key=lambda row:(min(row[2]['recall']),row[2]['macro_f1'],-sum(abs(w-1) for w in row[1])))
    return standard,coverage


def partition(shape):
    r,c=np.indices(shape)
    return (r//25+2*(c//25))%5


def subsets(group,eligible):
    # A separate geographic control is not used by feature/weight selection.
    control=eligible & (group==0)
    dev=eligible & (distance_transform_edt(group!=0)>5)
    for k in range(1,5):
        test=dev & (group==k)
        train=dev & (distance_transform_edt(group!=k)>5)
        yield train,test,control


def fit_options(data,y,train,held):
    return trials({k:v[train] for k,v in data.items()},y[train],{k:v[held] for k,v in data.items()})


def select(data,y,eligible):
    blocks=partition(y.shape)
    oof={k:np.zeros((*y.shape,3)) for k in CANDIDATES}
    dev=np.zeros_like(eligible)
    count=[]
    for fit,held,control in subsets(blocks,eligible):
        result=fit_options(data,y,fit,held)
        count.append([int(fit.sum()),int(held.sum())])
        for k in oof:
            oof[k][held]=result[k]
        dev|=held
    main,cover=choose(y[dev],{k:p[dev] for k,p in oof.items()})
    chosen,weights,tuned=main
    raw={k:objective(y[dev],1+p[dev].argmax(1)) for k,p in oof.items()}
    # Evaluate the locked recipe once. Control labels do not choose the recipe.
    hold=fit_options(data,y,dev,control)
    checks={k:objective(y[control],1+p.argmax(1)) for k,p in hold.items()}
    checks['selected']=objective(y[control],1+(hold[chosen]*weights).argmax(1))
    checks['coverage']=objective(y[control],1+(hold[cover[0]]*cover[1]).argmax(1))
    return dict(selected=chosen,weights=weights,tuned=tuned,raw=raw,control=checks,
                coverage=dict(selected=cover[0],weights=cover[1],tuned=cover[2]),
                dev_rows=int(dev.sum()),control_rows=int(control.sum()),folds=count,
                control_n=np.bincount(y[control],minlength=4)[1:].tolist())


def variants(radar,structure,detail,terrain):
    # Signs and curvatures of the spring, green and autumn trajectory in dB.
    differences=[]
    for i in (0,9,18):
        spring,green,fall=(radar[...,i+j] for j in (2,3,4))
        differences.extend((green-spring,green-fall,fall-spring))
    base=np.concatenate([radar,structure],axis=-1)
    time=np.concatenate([base,detail,np.stack(differences,axis=-1)],axis=-1)
    return dict(original=base,texture=time,slope=np.concatenate([time,terrain],axis=-1))


def load_detail(path):
    rec=json.loads((path/'radar_detail.json').read_text(encoding='utf8'))
    for file,key in [(path/'radar_detail.npz','sha256'),(path/'radar_features.npz','source'),
                     (path.parents[1]/'xilutian21/canopy_structure.tif','canopy')]:
        if hashlib.sha256(file.read_bytes()).hexdigest()!=rec[key]:
            raise ValueError('Feature source changed: '+file.name)
    with np.load(path/'radar_detail.npz',allow_pickle=False) as src:
        return dict(src),rec


def estimate(path,base,target,labels,ext,structure,mask):
    if hashlib.sha256(mask.astype('uint8').tobytes()).hexdigest()!=MASK_SHA:
        raise ValueError('Unexpected cohort')
    detail,rec=load_detail(path)
    data=variants(base,structure,detail['detail2021'],detail['terrain'])
    eligible=ext & (labels>0) & np.isfinite(data['slope']).all(-1)
    meta=select(data,labels,eligible)
    # Shift compensation uses exterior unlabelled cells. Only dynamic features shift.
    a=np.concatenate([base,detail['detail2021']],axis=-1)
    b=np.concatenate([target,detail['detail2025']],axis=-1)
    both=ext & np.isfinite(a).all(-1)&np.isfinite(b).all(-1)
    offset=np.median(b[both]-a[both],axis=0)
    test=variants(target-offset[:27],structure,detail['detail2025']-offset[27:],detail['terrain'])
    good=mask & np.isfinite(test['slope']).all(-1)
    pred=np.zeros(mask.shape,'uint8')
    cover=np.zeros_like(pred)
    unweighted=np.zeros_like(pred)
    margin=np.zeros_like(pred)
    votes=np.zeros_like(pred)
    if good.any():
        results=trials({k:v[eligible] for k,v in data.items()},labels[eligible],{k:v[good] for k,v in test.items()})
        p=results[meta['selected']]*meta['weights']
        p/=p.sum(axis=1,keepdims=True)
        label=1+p.argmax(1)
        pred[good]=label
        recall=meta['coverage']
        cover[good]=1+(results[recall['selected']]*recall['weights']).argmax(1)
        unweighted[good]=1+results[meta['selected']].argmax(1)
        ranked=np.sort(p,axis=1)
        margin[good]=np.rint(100*(ranked[:,2]-ranked[:,1])).astype('uint8')
        votes[good]=np.sum([1+results[k].argmax(1)==label for k in CANDIDATES[:-1]],axis=0)
    meta.update(n_trees=TREES,seed=SEED,block_m=750,buffer_m=150,train_n=int(eligible.sum()),
                counts=np.bincount(pred[mask],minlength=4).tolist(),feature_source=rec,
                low_margin=int((good&(margin<15)).sum()),uncertain=int((good&(votes<=2)).sum()),
                offset=offset.round(5).tolist(),n_features={k:v.shape[-1] for k,v in data.items()})
    return dict(balanced=pred,coverage=cover,unweighted=unweighted,
                balanced_margin_pct=margin,balanced_votes=votes),meta
