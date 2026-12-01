from pathlib import Path
import sys, json, math, copy
from collections import defaultdict
from functools import lru_cache
W=Path(__file__).resolve().parent
FUND=W.parent/'mandates'
sys.path[:0]=[str(FUND),str(W.parent/'us_allocations')]
from evaluate import Index, R, S, FUNDS, targets, active_tstat, summarise
from capped import M, A, DatedInputs, MovingCriteria
from bta import events as E
from bta.engine import Rules, run_protocol
from bta.protocol import target_weights
import study
records=M.load_events()
K=('CHIPS','IRA','MAT','EU')
DESIGNS=K+('fixed','R6','D75')
US=K[:3]
@lru_cache(None)
def original(k):return Index(k)

@lru_cache(None)
def index(k,gate='binding',drop='',pilot=False):
    orig=original(k)
    z=copy.copy(orig)
    inp=z.inp=copy.copy(orig.inp)
    inp.universe={t:v for t,v in inp.universe.items() if t!=drop}
    inp.feature_cache={}
    if k=='MAT':
        events=[r for r in records if not pilot or r['basis']=='pilot']
        rows=M.gate_rows(gate,events=events)
    else:rows=E.gate_rows(z.region,gate,events=[r for r in E.load_events() if r['ticker']!=drop])
    rows=[r for r in rows if r['ticker'] in inp.universe]
    inp.policy=[{c:r[c] for c in ('ticker','start_date','end_date')} for r in rows]
    inp.gate_rows=rows
    with R.benchmark_of(z.spec):
        z.start,_=R.first_start(inp,z.region,z.spec['window_start'])
    if k=='MAT':
        data=DatedInputs(inp,'US')
        z.base=MovingCriteria(data,z.setup.inception,z.setup.tax)
    else:
        kw=S.DI.Dated().kw('dated_inputs',inp,z.region)
        data=kw['dated']
        z.base=S.Criteria(z.region,z.spec,inp.universe,**kw)
    z.pillars=S.PillarCriteria(z.base,S.PillarData(inp,z.region,data))
    return z

def members(des):return (des,) if des in K else US

def roster_candidates(k):
    return sorted(set(E.basket_of(original(k).spec)) & set(original(k).inp.universe))

def settings(des,gate='binding',drop='',pilot=False):
    return {k:index(k,gate,drop if drop in roster_candidates(k) else '',pilot and k=='MAT') for k in members(des)}

def opening(des,**kw):return max(z.start for z in settings(des,**kw).values())

class Adjust:
    def __init__(self,old,key):
        self.old,self.key=old,key
    def score(self,t,d,feat,rows):
        from signals import value
        out=dict(self.old.score(t,d,feat,rows))
        out[self.key]=out[self.key]+.05*value('execution',t,d)
        return out

@lru_cache(None)
def book(z,start,variant='base'):
    k=z.name; s,q,w=FUNDS[k]
    if variant=='eligible':s,q='hold','all'
    if variant=='pooled' and k=='EU':w='equal_pool'
    if variant=='program_equal' and k=='MAT':w='equal_basket'
    if variant in ('p3','p3a') and k!='MAT':w='p3'
    if variant=='p3a' and k!='MAT':
        class NetworkCriteria:
            def score(self,t,d,feat,rows):
                v=z.base.score(t,d,feat,rows)
                return dict(v,p3=float(v['p3a']))
        rules=Rules(hold_all=True,scheme=w) if s=='hold' else Rules(filter_score=s,scheme=w,**S.ENTRY[q])
        with R.benchmark_of(z.spec): res=run_protocol(z.inp,z.region,z.spec,NetworkCriteria(),rules,start,R.COST[z.region],z.mark)
        tab=targets(res)
        return {m['date']:dict(tab[m['date']]) for m in res['monthly']}
    if variant=='score_execution' and s!='hold':
        cr=Adjust(z.pillars if s=='moving_mom' else z.base,s)
        rules=Rules(filter_score=s,scheme=w,**S.ENTRY[q])
        with R.benchmark_of(z.spec):res=run_protocol(z.inp,z.region,z.spec,cr,rules,start,R.COST[z.region],z.mark)
        S.check_purchases(res,rules)
    else:res=z.run(s,q,w,start=start)
    ts=targets(res); dates=[a['date'] for a in res['monthly']]
    return {d:dict(ts[d]) for d in dates}

spy=M.read_series(M.MAT/'raw'/'prices'/'SPY.csv')

@lru_cache(None)
def vgk():
    z=original('EU')
    return {d:z.inp.price('VGK',d,'EU') for d in z.inp.prices['VGK'] if '2022-09-01'<d<='2026-08-31'}

@lru_cache(None)
def calendar_sector(z,start):
    with R.benchmark_of(z.spec):
        ds=R.calendar(z.inp,z.region,start)
    legs={b['etf']:b['budget'] for b in z.spec['baskets'].values()}
    return {d:sum(w*(z.inp.price(t,d,z.region)/z.inp.price(t,a,z.region)-1) for t,w in legs.items()) if i else 0. for i,d in enumerate(ds) for a in [ds[i-1]]}

def replay(des,variant='base',gate='binding',drop='',pilot=False,start=None,fees=1.,strength=.25,lag=0,account=None):
    from signals import value
    ix=settings(des,gate,drop,pilot)
    if start is None:start=max(z.start for z in ix.values())
    books={k:book(z,start,variant if variant in ('eligible','pooled','program_equal','p3','p3a','score_execution') else 'base') for k,z in ix.items()}
    ds=list(next(iter(books.values())))
    assert all(list(b)==ds for b in books.values())
    if account:ds=[d for d in ds if d>=account]
    region=next(iter(ix.values())).region
    owners={t:z for z in ix.values() for t in E.basket_of(z.spec)}
    sectors={k:calendar_sector(z,start) for k,z in ix.items()}
    sec=100.;cash=100.;v={};out=[];lastset=None;held_evidence=set()
    for i,d in enumerate(ds):
        if i:
            for t in list(v):
                Z=owners[t];v[t]*=Z.inp.price(t,d,region)/Z.inp.price(t,ds[i-1],region)
                if t=='EDF.PA' and d=='2023-06-30':cash+=v.pop(t)
            sec*=1+sum(a[d] for a in sectors.values())/len(ix)
        nav0=sum(v.values())+cash
        budget={k:1. for k in ix} if len(ix)==1 else study.budgets('fixed' if variant=='eligible' else des,study.signals(d))
        target=defaultdict(float); weights_by={}; flags={}; anyheld=set()
        for k,z in ix.items():
            b=books[k][d]
            groups=E.basket_of(z.spec)
            # Retain the original Europe basket budgets when tilting; U.S. sleeves pool their holdings.
            gp=defaultdict(dict)
            for t,wt in b.items():gp[groups[t] if k=='EU' or (k=='MAT' and variant in ('program_equal','program_four')) else 'pool'][t]=wt
            factor=dict.fromkeys(b,0.)
            if variant in ('plan','operating','capacity','output','milestone','receipts','execution','network','both_ends','network_archive','execution_archive','network_core','all_cues','schedule','on_time','units_presence','units_change'):
                for t in b:
                    factor[t]=value(variant,t,d,lag)
                    if factor[t]:flags[k+'/'+t]=factor[t]
            if variant=='static_matched' and k!='MAT':
                from bta.scoring import s_p3a
                from types import SimpleNamespace
                factor={t:round(s_p3a(SimpleNamespace(**z.base.static[z.base.alias[t]])),4) for t in b}
            raw={}
            for g,part in gp.items():
                total=1/len(gp) if k=='MAT' and variant=='program_four' else sum(part.values())
                weighted={t:v0*(1+strength*factor[t]) for t,v0 in part.items()}
                mass=sum(weighted.values())
                raw.update({t:total*v0/mass for t,v0 in weighted.items()})
            weights_by[k]={t:min(.35,v0)*budget[k] for t,v0 in raw.items()}
            for t,wt in weights_by[k].items():target[t]+=wt
            anyheld.update(b)
        if variant=='pooled' and len(ix)>1:
            # Equal issuer weights across the union of the selected names, ignoring original policy budgets.
            target={t:sum(budget.values())/len(anyheld) for t in anyheld}
        if variant=='five_groups' and len(ix)>1:
            by=defaultdict(set)
            for k in ix:
                groups=E.basket_of(ix[k].spec)
                for t in books[k][d]:
                    g=groups[t] if k=='MAT' else k
                    by['IRA' if g=='ira45x' else g].add(t)
            target=defaultdict(float)
            for ts in by.values():
                for t in ts:target[t]+=sum(budget.values())/(len(by)*len(ts))
        target={t:min(.35,v0) for t,v0 in target.items()}
        quarterly_skip=variant=='quarterly' and i and not R.is_quarter_end(d) and set(target)==lastset
        if quarterly_skip:
            # Limited interim sales on breach of cap; do not restore all other weights.
            drift={t:a/nav0 for t,a in v.items()}
            target={t:min(.35,wt) for t,wt in drift.items()}
        v,cash,fee,trade,_=R.rebalance(v,cash,target,R.COST[region]*fees/10000)
        nav=cash+sum(v.values());assert abs(nav0-fee-nav)<1e-8
        assert max(target.values(),default=0)<=.35+1e-12 and cash>=-1e-8
        out.append(dict(date=d,nav=nav,sector=sec,cash=cash/nav,turn=trade/nav0,fee=fee,weights=target,flags=flags))
        lastset=set(target)
    return out

