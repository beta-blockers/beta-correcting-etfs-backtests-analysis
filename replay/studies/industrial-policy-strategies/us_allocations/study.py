"""Replay dated policy books at issuer level. Selection is written before the holdout is evaluated."""
from pathlib import Path
from collections import defaultdict
from itertools import groupby
from math import isclose, prod, sqrt, expm1, log1p
from statistics import mean, stdev
import json
import sys

work=Path(__file__).resolve().parent
sys.path.insert(0,str(work.parent/'mandates'))
from evaluate import R, summarise

F=json.loads((work/'frozen.json').read_text())
dates=F['dates']
lookback_dates=F['warm_dates']
policies=('CHIPS','IRA','MAT')
equal={p:1/3 for p in policies}
sector=F['sector_targets']
px={**F['prices'],**F['signals']}
validation_end='2025-12-31'
test_start='2026-01-31'
return_keys=('R6','R12')
risk_keys=('D75','Dtrend','Dvol')
candidate_keys=('fixed',*return_keys,*risk_keys)
all_keys=(*candidate_keys,'eligible','sector','spy')

def close(a,b):
    return isclose(a,b,rel_tol=2e-12,abs_tol=2e-11)

def level_return(t,start,end):
    return px[t][end]/px[t][start]-1

def signals(d):
    i=lookback_dates.index(d)
    prior=lookback_dates[:i]
    known=prior[-1]
    assert known<d and len(prior)>=13
    history={p:[sum(w*level_return(t,a,b) for t,w in weights.items())
                for a,b in zip(prior[-13:-1],prior[-12:])] for p,weights in sector.items()}
    row={'signal_asof':known}
    for length in (6,12):
        for p in policies:
            row[f'{p}_{length}m']=prod(1+r for r in history[p][-length:])-1
    row['spy_close']=px['SPY'][known]
    row['spy_sma10']=mean(px['SPY'][stamp] for stamp in prior[-10:])
    mix=[mean(vals) for vals in zip(*(history[p][-6:] for p in policies))]
    row['sector_vol6']=stdev(mix)*sqrt(12)
    return row

def budgets(key,s):
    if key in return_keys:
        h=int(key[1:])
        scores={p:s[f'{p}_{h}m'] for p in policies}
        highest=max(scores.values())
        winners=[p for p,v in scores.items() if abs(v-highest)<1e-12]
        return {p:0.25+float(p in winners)*0.25/len(winners) for p in policies}
    budget=1.0
    if key=='D75':
        budget=0.75
    if key=='Dtrend' and s['spy_close']<s['spy_sma10']:
        budget=0.60
    if key=='Dvol':
        v=s['sector_vol6']
        budget=1.0 if v==0 else min(1.,max(.60,.15/v))
    return {p:budget/3 for p in policies}

def portfolio_target(key,d,signal,basket=None,stock_books=None):
    if key=='spy':
        return {'SPY':1.0},{},{},{}
    b=budgets(key,signal)
    benchmark=key=='sector' or basket=='sector'
    stocks = F['books']['selected'] if stock_books is None else stock_books
    if key=='eligible' or basket=='eligible':
        stocks = F['books']['eligible']
    sleeves = sector if benchmark else stocks[d]
    legs={p:{t:w*b[p] for t,w in leg.items()} for p,leg in sleeves.items()}
    totals=defaultdict(float)
    for leg in legs.values():
        for t,w in leg.items():
            totals[t]+=w
    target=dict(totals) if benchmark else {t:min(.35,w) for t,w in totals.items()}
    allocations={p:{t:w*target[t]/totals[t] for t,w in leg.items()} for p,leg in legs.items()}
    policy_equity={p:sum(leg.values()) for p,leg in allocations.items()}
    assert close(sum(policy_equity.values()),sum(target.values()))
    assert min(target.values())>0 and sum(target.values())<=1+1e-12
    if not benchmark:
        assert max(target.values())<=.35 and all(w<=.35+1e-12 for leg in sleeves.values() for w in leg.values())
    return target,b,policy_equity,allocations

def simulate(key,calendar,bps=10,schedule=None,basket=None,stock_books=None):
    rate=0 if key in ('sector','spy') or basket=='sector' else bps/10000
    values,cash={},100.
    tape=[]
    for i,d in enumerate(calendar):
        if i:
            for t in values:
                values[t]*=px[t][d]/px[t][calendar[i-1]]
        signal=signals(d)
        current=key if schedule is None else schedule[d]
        target,budget,by_policy,alloc=portfolio_target(current,d,signal,basket,stock_books)
        before=sum(values.values())+cash
        values,cash,fee,traded,_=R.rebalance(values,cash,target,rate)
        after=sum(values.values())+cash
        assert close(before-fee,after)
        assert close(fee,traded*rate)
        assert close(cash/after+sum(target.values()),1)
        tape.append({'date':d,'nav':after,'pre':before,'fee':fee,'traded':traded,
                     'trade_fraction':traded/before,'cash':cash/after,'budget':budget,'policy':by_policy,
                     'weights':target,'allocations':alloc})
    return tape

def retrows(run):
    return [b['nav']/a['nav']-1 for a,b in zip(run,run[1:])]

def capture(returns,benchmark):
    sample=[(r,m) for r,m in zip(returns,benchmark,strict=True) if m<0]
    if not sample:
        return None,0
    g=lambda series:expm1(mean(log1p(x) for x in series))
    r,m=zip(*sample)
    return g(r)/g(m),len(sample)

def drawdown(run,base):
    peak=base
    peak_i=0
    worst=0.
    first=bottom=0
    for i,r in enumerate(run):
        v=r['nav']
        if v>=peak:
            peak,peak_i=v,i
        drop=v/peak-1
        if drop<worst:
            worst,first,bottom,high=drop,peak_i,i,peak
    if worst==0.:
        return dict(dd=0.,peak=None,trough=None,recovery=None,recovery_months=0,underwater_months=0)
    rec=next((j for j in range(bottom+1,len(run)) if run[j]['nav']>=high-1e-11),None)
    return dict(dd=worst,peak=run[first]['date'],trough=run[bottom]['date'],
                recovery=None if rec is None else run[rec]['date'],
                recovery_months=None if rec is None else rec-bottom,
                underwater_months=None if rec is None else rec-first)

def stats(r,spy,sector_b,initial=100.):
    ds=[x['date'] for x in r]
    assert ds==[x['date'] for x in spy]==[x['date'] for x in sector_b]
    z=summarise(ds,[x['nav'] for x in r],base=initial)
    out=drawdown(r,initial)
    assert close(z['max_drawdown_monthly'],out['dd'])
    def per_policy(p):
        obs=[x['policy'][p] for x in r if p in x['policy']]
        return {'min':min(obs),'max':max(obs),'avg':mean(obs)} if obs else None
    cap,n=capture(retrows(r),retrows(spy))
    sector_cap,ns=capture(retrows(r),retrows(sector_b))
    return dict(out,ret=z['total_return'],cagr=z['CAGR'],months=len(r)-1,
        cap=cap,n_down=n,sector_cap=sector_cap,n_down_sector=ns,
        annual_turn=sum(m['trade_fraction'] for m in r[1:])*12/(len(r)-1),
        gross=sum(x['traded'] for x in r),fees=sum(x['fee'] for x in r),
        first_fee=r[0]['fee'],min_eq=min(1-x['cash'] for x in r),avg_eq=mean(1-x['cash'] for x in r),
        max_cash=max(x['cash'] for x in r),avg_cash=mean(x['cash'] for x in r),
        min_n=min(len(x['weights']) for x in r),max_n=max(len(x['weights']) for x in r),
        max_w=max(max(x['weights'].values()) for x in r),
        all_policy_dates=sum(all(x['policy'].get(p,0)>0 for p in policies) for x in r),
        marks=len(r),exposures={p:per_policy(p) for p in policies})

def choose(measures):
    r=max(return_keys,key=lambda k:(measures[k]['ret'],k=='R12'))
    def rank(k,col):
        v=measures[k][col]
        if v is None:
            return 0
        loss=lambda x:-x if col=='dd' else x
        return 1+sum(loss(measures[m][col])<loss(v)-1e-12 for m in risk_keys)
    ranks={k:[rank(k,'dd'),rank(k,'cap')] for k in risk_keys}
    d=min(risk_keys,key=lambda k:(sum(ranks[k]),-measures[k]['dd'],measures[k]['cap'] or 0.,risk_keys.index(k)))
    return r,d,ranks

def fold_return(tape,a,b):
    lookup={h['date']:h['nav'] for h in tape}
    base=100. if a==dates[0] else lookup[a]
    return lookup[b]/base-1

def evaluate_set(runs):
    return {k:stats(run,runs['spy'],runs['sector']) for k,run in runs.items()}

def main():
    ds_val=[d for d in dates if d<=validation_end]
    validation={k:simulate(k,ds_val) for k in all_keys}
    scores=evaluate_set(validation)
    r,d,ranks=choose(scores)
    splits=[dates[0],'2025-03-31','2025-06-30','2025-09-30',validation_end]
    folds={k:[fold_return(v,a,b) for a,b in zip(splits,splits[1:])] for k,v in validation.items()}
    assert all(close(prod(x+1 for x in q)-1,scores[k]['ret']) for k,q in folds.items())
    origins=[]
    for a,b in zip(splits[1:-1],splits[2:]):
        cut=ds_val[ds_val.index(a)-1]
        earlier={k:[h for h in v if h['date']<=cut] for k,v in validation.items()}
        r0,d0,_=choose(evaluate_set(earlier))
        origins.append({'cut':cut,'start':a,'end':b,'return_rule':r0,'return':fold_return(validation[r0],a,b),
                        'down_rule':d0,'down_return':fold_return(validation[d0],a,b),'fixed_return':fold_return(validation['fixed'],a,b)})
    # Invest through the successive provisional selections and charge changes of rule in the shared issuer account.
    # Measure a quarter from the value before its opening rebalance to the value before the next quarter's rebalance.
    # At the end of December keep the last rule and include the normal closing rebalance.
    rolling={}
    for family,field in [('return','return_rule'),('down','down_rule'),('fixed',None)]:
        schedule={t:'fixed' for t in ds_val}
        for row in origins:
            if field:
                for t in ds_val:
                    if t>=row['start']:
                        schedule[t]=row[field]
        tape={h['date']:h for h in simulate('fixed',ds_val,schedule=schedule)}
        for row in origins:
            a,b=row['start'],row['end']
            end=tape[b]['nav' if b==validation_end else 'pre']
            row[family+'_switched']=end/tape[a]['pre']-1
        rolling[family]=tape[validation_end]['nav']/tape[origins[0]['start']]['pre']-1
        assert close(rolling[family],prod(1+o[family+'_switched'] for o in origins)-1)
    lock={'return':r,'down':d,'ranks':ranks,'validation':scores,'folds':folds,'origins':origins,'rolling':rolling}
    (work/'selection.json').write_text(json.dumps(lock,indent=2,allow_nan=False))
    print('2025 selection locked:',r,d,'ranks',ranks,flush=True)
    panels={'full':dates,'test':[j for j in dates if j>=test_start]}
    core=['fixed',r,d,'eligible','sector','spy']
    results={}
    paths={}
    fees=[]
    matched=[]
    for window,calendar in panels.items():
        runs={k:simulate(k,calendar) for k in all_keys}
        results[window]=evaluate_set(runs)
        paths[window]={k:runs[k] for k in core}
        for k in ('fixed',r,d):
            for basket in ('selected','eligible','sector'):
                tape=runs[k] if basket=='selected' else simulate(k,calendar,basket=basket)
                v=stats(tape,runs['spy'],runs['sector'])
                if k=='fixed':
                    key={'selected':'fixed','eligible':'eligible','sector':'sector'}[basket]
                    assert all(close(a['nav'],b['nav']) for a,b in zip(tape,runs[key],strict=True))
                for month in tape:
                    matched.append(dict(window=window,allocation=k,basket=basket,date=month['date'],nav=month['nav'],
                        fee_usd=month['fee'],cash_weight=month['cash'],net_window_return=v['ret'],max_drawdown=v['dd']))
        for bps in (0,10,25):
            for k in ('fixed',r,d,'eligible'):
                active=runs[k] if bps==10 else simulate(k,calendar,bps)
                fees.append(dict(window=window,rule=k,bps=bps,ret=active[-1]['nav']/100-1,
                                 dd=drawdown(active,100)['dd'],fees=sum(x['fee'] for x in active)))
    reference=json.loads((work.parent/'corrections'/'corrected-proposals.json').read_text())['us']
    for k,z,col in [('fixed','selected','nav'),('eligible','eligible','nav'),('sector','selected','etf')]:
        rows=paths['full'][k]
        assert all(close(h['nav'],old) for h,old in zip(rows,reference[z][col],strict=True))
        if col=='nav':
            for h,old in zip(rows,reference[z]['hist'],strict=True):
                assert h['weights'].keys()==old['weights'].keys() and all(close(v,old['weights'][t]) for t,v in h['weights'].items())
                assert close(h['fee'],old['cost']) and close(h['cash'],old['cash_weight'])
            assert close(results['full'][k]['gross'],reference[z]['summary']['turn'])
    stress=[('Tariff decisions','2025-01-31','2025-04-30'),('Federal shutdown','2025-09-30','2025-11-30')]
    market=retrows(paths['full']['spy'])
    for negative,idxs in groupby(range(len(market)),key=lambda j:market[j]<0):
        ids=list(idxs)
        if negative: stress.append(('SPY decline',dates[ids[0]],dates[ids[-1]+1]))
    episodes=[]
    for label,a,b in stress:
        sl=slice(dates.index(a),dates.index(b)+1)
        values={}
        for k in core:
            part=paths['full'][k][sl]
            values[k]={'ret':part[-1]['nav']/part[0]['nav']-1,'dd':drawdown(part,part[0]['nav'])['dd']}
        episodes.append({'label':label,'start':a,'end':b,'values':values})
    payload=dict(lock=lock,core=core,results=results,paths=paths,stress=episodes,fees=fees,matched=matched,
                 signals={day:signals(day) for day in dates})
    (work/'findings.json').write_text(json.dumps(payload,separators=(',',':'),allow_nan=False))
    for window,table in results.items():
        print(window)
        for k,a in table.items():
            print(k,*(round(a[c]*100,2) if a[c] is not None else None for c in ('ret','cagr','dd','cap','sector_cap','annual_turn','min_eq','avg_eq')),a['peak'],a['trough'],a['recovery'])
    print('validation',[(k,[round(100*v,2) for v in folds[k]],round(scores[k]['ret']*100,1),round(scores[k]['dd']*100,1),round(scores[k]['cap']*100,1)) for k in candidate_keys])
    print('origins',origins)
    print('episodes',[(h['label'],h['start'],h['end']) for h in episodes])

if __name__=='__main__':
    main()

