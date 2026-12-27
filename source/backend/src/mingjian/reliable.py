"""Conservative outer bounds and simultaneous finite-look binomial screening."""
import json
import time
from functools import lru_cache
import numpy as np
from scipy.special import expit,logit
from scipy.stats import beta

def encoded_domain(b,adapter,x,lo,hi,mutable):
    # Enumerate all category codes, and both numeric endpoints (monotone scaler).
    rows=[x]
    spans=[]
    for i,k in enumerate(b.features):
        start=len(rows)
        if i in mutable:
            for value in (range(len(adapter.categories[k])) if k in adapter.categories else (lo[i],hi[i])):
                row=x.copy()
                row[i]=value
                rows.append(row)
        else:
            rows.append(x)
        spans.append(slice(start,len(rows)))
    a=b.encode(adapter.decode(np.array(rows))).astype(float)
    low,high=a[0].copy(),a[0].copy()
    for k,s in zip(b.features,spans):
        ids=b.groups[k]
        low[ids]=a[s][:,ids].min(0)
        high[ids]=a[s][:,ids].max(0)
    return a,spans,low,high

def linear_bounds(b,a,spans,forced,k):
    w=b.estimator.coef_[0]
    base=float(a[0]@w+b.estimator.intercept_[0])
    out=[]
    for sign in (-1,1):
        gains=[]
        value=sign*base
        for i,s in enumerate(spans):
            ids=b.groups[b.features[i]]
            gain=max(sign*((a[s][:,ids]-a[0,ids])@w[ids]))
            if forced[i]:
                value+=gain
            else:
                gains.append(max(0,gain))
        out.append(sign*(value+sum(sorted(gains,reverse=True)[:k-int(sum(forced))])))
    return expit(out)

def leaf_range(nodes,low,high):
    leaves=[]
    stack=[0]
    while stack:
        node=nodes[stack.pop()]
        if 'leaf' in node:
            leaves.append(node['leaf'])
        else:
            i=int(node['split'][1:])
            t=node['split_condition']
            # Include both branches near float32 splits.
            tol=1e-6*(1+abs(t))
            if low[i]<=t+tol:stack.append(node['yes'])
            if high[i]>=t-tol:stack.append(node['no'])
    return min(leaves),max(leaves)

@lru_cache(16)
def forest(est):
    booster=est.get_booster()
    config=json.loads(booster.save_config())['learner']
    if config['objective']['name']!='binary:logistic' or config['gradient_booster']['name']!='gbtree':
        raise ValueError('unsupported booster')
    bias=logit(float(config['learner_model_param']['base_score'].strip('[]')))
    def flatten(node):
        yield node['nodeid'],node
        for child in node.get('children',[]):yield from flatten(child)
    return bias,[dict(flatten(json.loads(tree))) for tree in booster.get_dump(dump_format='json')]

def bounds(b,adapter,x,lo,hi,mutable,k,target,down):
    c=b.calibrator
    slope,offset=(float(c.coef_[0,0]),float(c.intercept_[0])) if c is not None else (1.,0.)
    # Wider than the actual 1e-7 clip to allow for float32 rounding.
    def cal(pair):
        v=expit(offset+slope*logit(np.clip(pair,9e-8,1-9e-8)))
        return [max(0.,float(min(v))-1e-6),min(1.,float(max(v))+1e-6)]
    def impossible(pair):
        return pair[0]>target if down else pair[1]<target
    interval=cal([0,1])
    result=dict(global_interval=interval,interval=interval,target=target,down=down,
                slope=slope,offset=offset,source='calibration',decision='unknown')
    if impossible(interval):
        return dict(result,decision='unreachable')
    if b.family not in ('logistic','tree','xgboost'):return result
    a,spans,l,h=encoded_domain(b,adapter,x,lo,hi,mutable)
    if b.family=='logistic':
        raw=linear_bounds(b,a,spans,(x<lo)|(x>hi),k)
    elif b.family=='tree':
        t=b.estimator.tree_
        nodes={}
        for i,f in enumerate(t.feature):
            if f<0:
                v=t.value[i,0]
                nodes[i]={'leaf':v[1]/v.sum()}
            else:
                nodes[i]=dict(split=f'f{f}',split_condition=t.threshold[i],
                              yes=t.children_left[i],no=t.children_right[i])
        raw=leaf_range(nodes,l,h)
    else:
        try:
            bias,trees=forest(b.estimator)
            limits=np.array([leaf_range(tree,l,h) for tree in trees])
            # Conservative padding for JSON rounding and float32 summation.
            pad=2e-6*(len(trees)+1)*(1+abs(bias)+np.abs(limits).max(1).sum())
            raw=expit(bias+limits.sum(0)+np.array([-pad,pad]))
        except (ValueError,KeyError,IndexError):
            return result
    pair=cal(raw)
    return dict(result,source=b.family,interval=pair,
                decision='constraint_infeasible' if impossible(pair) else 'unknown')

@lru_cache(4096)
def interval(w,n):
    alpha=.05/(24*5*2)
    return (float(beta.ppf(alpha,w,n-w+1)) if w else 0.,
            float(beta.isf(alpha,w+1,n-w)) if w<n else 1.)

def noise(vector,n,rng,mutable,categorical,scales,lower,upper,integer_fields,mult=1.):
    rows=np.tile(vector,(n,1))
    for i in mutable:
        if i not in categorical:
            rows[:,i]=np.clip(rows[:,i]+rng.normal(0,.005*mult*scales[i],n),lower[i],upper[i])
            if i in integer_fields: rows[:,i]=np.rint(rows[:,i])
    return rows

def race(pool,trace,adapter,success,domain,rng,remaining,deadline,risk,variant,count):
    spent=0
    for r in pool:r.update(n=0,wins=0,verdict='pending',history=[])
    for n in ([128] if variant=='fixed' else [8,16,32,64,128]):
        if time.perf_counter()>=deadline:break
        pending=[r for r in pool if r['verdict']=='pending']
        pending.sort(key=lambda r:(r['distance'],r['changed'],r['support_distance']))
        batch=[]
        for r in pending:
            m=n-r['n']
            if spent+m>remaining:break
            batch.append(noise(r['vector'],m,rng,*domain))
            spent+=m
        if not batch:break
        passed=success(adapter.probability(np.vstack(batch)))
        pos=0
        for r,rows in zip(pending,batch):
            r['wins']+=int(passed[pos:pos+len(rows)].sum())
            pos+=len(rows)
            r['n']=n
            low,high=interval(r['wins'],n)
            r['verdict']='pass' if low>=1-risk else 'fail' if high<1-risk else 'pending'
            r['history'].append(dict(n=n,low=low,high=high,rate=r['wins']/n))
        if sum(r['verdict']=='pass' for r in pool)>=count:
            worst=sorted(r['distance'] for r in pool if r['verdict']=='pass')[count-1]
            if not any(r['distance']<=worst and r['verdict']=='pending' for r in pool):break
    for r in pool:
        r['screening_input_validity']=r['wins']/max(1,r['n'])
        trace[r['candidate_id']].update(**{key:r[key] for key in ('n','history','verdict','support_distance','screening_input_validity')},selection_status='screened')
    measured=[r for r in pool if r['n']]
    measured.sort(key=lambda r:(r['verdict']!='pass',0 if r['verdict']=='pass' else -r['history'][-1]['low'],r['distance'],r['changed'],r['support_distance']))
    return measured,spent
