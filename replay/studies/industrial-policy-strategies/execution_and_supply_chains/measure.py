from model import *
from signals import ledger, value
from statistics import mean,stdev
from math import log,exp,sqrt,prod
from itertools import product
from datetime import date
import random,csv,io
OUT=W/'tables';OUT.mkdir(exist_ok=True)
BASE_KEYS=('plan','operating','schedule','on_time','capacity','output','milestone','receipts','execution','score_execution','network','both_ends','network_core','network_archive','execution_archive','all_cues','p3','p3a','static_matched','units_change','units_presence')
def dump(name,rows):
    if not rows:return
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with (OUT/(name+'.csv')).open('w',newline='') as f:
        c=csv.DictWriter(f,fields);c.writeheader();c.writerows(rows)
def bench(des):return vgk() if des=='EU' else spy
def hac(a,b):
    if len(a)<2 or max(abs(log(x/y)-log(v/u)) for x,y,v,u in zip(a[1:],a,b[1:],b))<1e-13:return None
    return active_tstat(a,b)['t_nw'] or None
def metrics(des,run,base=None):
    ds=[r['date'] for r in run];n=len(ds)-1
    nav=[r['nav'] for r in run];s=[r['sector'] for r in run]
    z=summarise(ds,nav);mk=bench(des)
    ix=[i for i,d in enumerate(ds) if d in mk];assert ix==list(range(len(ix)))
    m=[mk[ds[i]]/mk[ds[0]]*100 for i in ix]
    a=[nav[i] for i in ix]
    out=dict(start=ds[0],end=ds[-1],months=n,net=nav[-1]/100-1,cagr=z['CAGR'],vol=z['monthly_vol_annualized'],dd=z['max_drawdown_monthly'],sector=s[-1]/100-1,t_sector=hac(nav,s),
             broad_end=ds[ix[-1]] if ix else None,broad_months=len(ix)-1,broad=m[-1]/100-1 if m else None,net_to_broad=a[-1]/100-1 if a else None,t_broad=hac(a,m),
             turn=sum(r['turn'] for r in run[1:])*12/n,cost=sum(r['fee'] for r in run),avg_cash=mean(r['cash'] for r in run))
    if base:
        assert ds==[r['date'] for r in base]
        bn=[r['nav'] for r in base];out['delta_net']=(nav[-1]-bn[-1])/100
        out['t_base']=hac(nav,bn)
        out['avg_reallocation']=mean(.5*(abs(r['cash']-b['cash'])+sum(abs(r['weights'].get(t,0)-b['weights'].get(t,0)) for t in set(r['weights'])|set(b['weights']))) for r,b in zip(run[:-1],base[:-1]))
        out['affected_intervals']=sum(any(abs(r['weights'].get(t,0)-b['weights'].get(t,0))>1e-10 for t in set(r['weights'])|set(b['weights'])) for r,b in zip(run[:-1],base[:-1]))
        out['changed_membership_intervals']=sum(set(r['weights'])!=set(b['weights']) for r,b in zip(run[:-1],base[:-1]))
        out['flagged_names']=' '.join(sorted({t.split('/')[-1] for r in run[:-1] for t in r['flags']}))
    return out
def placebo(run,base):
    # Sign flip the sum of monthly log excess returns in each calendar quarter, retaining intra-quarter dependence.
    groups=defaultdict(float)
    for a,b,x,y in zip(run,run[1:],base,base[1:]):
        d=b['date'];groups[(d[:4],(int(d[5:7])-1)//3)]+=log(b['nav']/a['nav'])-log(y['nav']/x['nav'])
    v=[h for h in groups.values() if abs(h)>1e-12]
    if not v:return 0,None
    a=abs(sum(v));return len(v),sum(abs(sum(s*x for s,x in zip(ss,v)))>=a-1e-12 for ss in product((-1,1),repeat=len(v)))/2**len(v)

def process():
    stats=[];series=[];poz=[];diagn=[];loos=[];launch=[];sens=[];groups=[];ranked=[]
    old=json.load(open(W.parent/'corrections'/'corrected-proposals.json'))
    old2=json.load(open(W.parent/'us_allocations'/'findings.json'))
    domselect={'full':{},'recent':{}}
    for des in DESIGNS:
        st=opening(des);base=replay(des)
        oldnav=[r['nav'] for r in (old['individual'][des]['selected']['hist'] if des in K else old2['paths']['full'][des])]
        assert len(base)==len(oldnav) and max(abs(a['nav']-b) for a,b in zip(base,oldnav))<1e-9
        for win,acc in [('full',None),('recent','2026-01-31')]:
            b=base if acc is None else replay(des,account=acc)
            if des not in K and acc:
                assert max(abs(a['nav']-h['nav']) for a,h in zip(b,old2['paths']['test'][des],strict=True))<1e-9
            for v in ('base','eligible')+BASE_KEYS:
                r=b if v=='base' else replay(des,v,account=acc)
                m=metrics(des,r,b)
                if v in ('execution','network','milestone','capacity','on_time','score_execution'):
                    m['nonzero_quarter_blocks'],m['quarter_sign_p']=placebo(r,b)
                lead=dict(strategy=des,window=win,variant=v)
                stats.append(lead|m)
                for a,x in zip(r,b):
                    series.append(lead|{k:a[k] for k in ('date','nav','sector','cash','turn','fee')}|{'broad_level':(bench(des)[a['date']]/bench(des)[b[0]['date']]*100 if a['date'] in bench(des) else None),'prior_strategy_nav':x['nav']})
                    if v in ('base','execution','network','score_execution','milestone','capacity','plan','operating','output','on_time','receipts') and (win=='full' or des not in K):
                        for t,wt in a['weights'].items():
                            poz.append(lead|dict(date=a['date'],ticker=t,weight=wt,baseline_weight=x['weights'].get(t,0),signal=max((val for key,val in a['flags'].items() if key.endswith('/'+t)),default=None)))
            for v in ('execution','network','milestone','capacity'):
                for label,p in [('half size',dict(strength=.125)),('extra quarter delay',dict(lag=3)),('twice trading fees',dict(fees=2))]:
                    r=replay(des,v,account=acc,**p)
                    ref=replay(des,account=acc,fees=2) if 'fees' in p else b
                    sens.append(dict(strategy=des,window=win,variant=v,test=label)|metrics(des,r,ref))
        # Rebuilt fresh capital and membership state at each valid quarterly launch.
        for gate in ('binding','announced'):
            first=opening(des,gate=gate)
            # The alternative budgets use the locked common-window signal history.
            if des not in K:first=max(first,'2024-12-31')
            ds=[r['date'] for r in replay(des,gate=gate,start=first)]
            for d in [a for a in ds if R.is_quarter_end(a)]:
                run=replay(des,gate=gate,start=d)
                m=metrics(des,run)
                launch.append(dict(strategy=des,gate=gate)|m)
        def add(label,rr,bb):
            diagn.append(dict(strategy=des,test=label,baseline_net=bb[-1]['nav']/100-1)|metrics(des,rr,bb))
        for label,v,fee in [('quarterly','quarterly',1),('double fees','base',2),('all eligible','eligible',1)]:
            add(label,replay(des,v,fees=fee),base)
        same=max(st,opening(des,gate='announced'));b=replay(des,start=same)
        add('announced on binding window',replay(des,gate='announced',start=same),b)
        for v in (['pooled'] if des=='EU' else ['program_equal','program_four'] if des=='MAT' else ['pooled','program_equal','program_four','five_groups'] if des not in K else []):
            add(v,replay(des,v),base)
        if 'MAT' in members(des):
            sd=max(st,opening(des,pilot=True))
            add('pilot rows only',replay(des,pilot=True,start=sd),replay(des,start=sd))
        for gate in ('binding','announced'):
            gs=opening(des,gate=gate)
            if des not in K:gs=max(gs,'2024-12-31')
            candidates=sorted({r['ticker'] for z in settings(des,gate).values() for r in z.inp.gate_rows})
            for t in candidates:
                ix=settings(des,gate,drop=t)
                if any(z.start is None for z in ix.values()):continue
                sd=max(gs,*[z.start for z in ix.values()])
                bb=replay(des,start=sd,gate=gate);rr=replay(des,drop=t,start=sd,gate=gate)
                m=metrics(des,rr,bb);loos.append(dict(strategy=des,gate=gate,omitted=t,baseline_net=bb[-1]['nav']/100-1)|m)
        print('Completed',des,flush=True)
    for name,rows in [('strategy_tests',stats),('monthly_paths',series),('issuer_weights',poz),('robustness',diagn),('leave_one_out',loos),('launch_dates',launch),('signal_sensitivity',sens),('dated_observations',ledger)]:dump(name,rows)
    return stats,diagn,loos,launch,sens
if __name__=='__main__':process()

