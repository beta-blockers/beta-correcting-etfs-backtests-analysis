"""Replay proposed 35% issuer limits, preserving the later entry and eligibility decisions."""
import csv,json,math
from collections import defaultdict
from evaluate import work,repo,S,R,Index,FUNDS,targets,summarise,active_tstat
from bta import allus as A, materials as M
from bta.dated_inputs import DatedInputs
from bta.criteria import MovingCriteria
from bta.engine import Rules,run_protocol

LIMIT=.35
def sim(indexes, cfgs, start, limit=LIMIT, daily_end=False):
    regions={indexes[u].region for u in cfgs}
    assert len(regions)==1
    region=next(iter(regions))
    result={u:indexes[u].run(*cfg,start=start) for u,cfg in cfgs.items()}
    tables={u:targets(x) for u,x in result.items()}
    etfs={u:indexes[u].etfs(x) for u,x in result.items()}
    calendar_rows=[[m['date'] for m in x['monthly']] for x in result.values()]
    dates=calendar_rows[0]
    assert all(ds==dates for ds in calendar_rows) and dates[0]==start
    markets=defaultdict(list)
    for u,table in tables.items():
        for t in {t for weights in table.values() for t in weights}: markets[t].append(u)
    def px(t,d):
        observed=[indexes[u].inp.price(t,d,region) for u in markets[t]]
        assert all(math.isclose(observed[0],p,rel_tol=1e-10) for p in observed)
        return observed[0]
    spec={u:1/len(tables) for u in tables}
    vals,cash={},100.
    hist,nav,costs,turn=[],[],0.,0.
    for i,d in enumerate(dates):
        if i:
            for t in list(vals):
                vals[t]*=px(t,d)/px(t,dates[i-1])
                if t=='EDF.PA' and d=='2023-06-30': cash+=vals.pop(t)
        book={}
        for u,table in tables.items():
            # Clip each raw target. The residual stays in cash in the sleeve.
            book[u]={t:spec[u]*min(limit,v) for t,v in table[d].items()}
        exposure=defaultdict(float)
        for weights in book.values():
            for t,v in weights.items():exposure[t]+=v
        target={t:min(limit,v) for t,v in exposure.items()}
        assert sum(target.values())<=1+1e-10
        pre=cash+sum(vals.values())
        vals,cash,fee,traded,_=R.rebalance(vals,cash,target,R.COST[region]/10000)
        post=cash+sum(vals.values());assert abs(pre-fee-post)<1e-8
        assert all(abs(vals[t]/post-v)<1e-10 for t,v in target.items())
        costs+=fee;turn+=traded;nav.append(post)
        hist.append({'date':d,'nav':post,'cash_weight':cash/post,'weights':target,'sleeves':book,'cost':fee})
    daily_nav=nav[-1];end=dates[-1]
    if daily_end:
        assert all(indexes[u].mark for u in cfgs)
        end=next(iter(result.values()))['dates'][-1]
        assert end>dates[-1]
        daily_nav=cash+sum(v*R.end_ratio(indexes[markets[t][0]].inp,t,dates[-1],region) for t,v in vals.items())
    info=summarise(dates,nav,end,daily_nav)
    chart_dates=dates+([end] if daily_end else [])
    chart_values=nav+([daily_nav] if daily_end else [])
    etf=R.mix_path({u:v[:len(chart_dates)] for u,v in etfs.items()},[spec]*(len(chart_dates)-1))
    info.update({'min_n':min(len(h['weights']) for h in hist),'max_n':max(len(h['weights']) for h in hist),
                 'n_end':len(hist[-1]['weights']),'max_w':max(max(h['weights'].values(),default=0.) for h in hist),
                 'first_w':hist[0]['weights'],'max_cash':max(h['cash_weight'] for h in hist),'cash_months':sum(h['cash_weight']>.00001 for h in hist),
                 'turn':turn,'cost':costs,'etf_return':etf[-1]/100-1,'mean_cash':sum(h['cash_weight'] for h in hist)/len(hist)})
    return {'summary':info,'hist':hist,'nav':chart_values,'etf':etf,'dates':chart_dates}

def regstats():
    indexes={u:Index(u) for u in list(FUNDS)}
    single={};single_launch={}
    for u,(score,q,scheme) in FUNDS.items():
        z=indexes[u];hist=z.run(score,q,scheme);start=z.start
        def portfolio(s,q,start,limit=LIMIT):
            return sim(indexes,{u:(s,q,scheme)},start,limit,daily_end=z.mark)
        opts=[('hold','all'),('moving','q50'),('moving','q75'),('moving_mom','q50'),('moving_mom','q75')]
        if u!='MAT':opts+=[('composite','q50'),('composite','q75')]
        rb={}
        for sc,ent in opts:
            raw=portfolio(sc,ent,start,1.0)
            expected=z.run(sc,ent,scheme)
            assert len(raw['nav'])==len(expected['nav'])
            assert all(abs(a-b)<1e-8 for a,b in zip(raw['nav'],expected['nav'])),(u,sc,ent)
            rb[sc+'_'+ent]=portfolio(sc,ent,start)['summary']
        selected=portfolio(score,q,start)
        bench=portfolio('hold','all',start)
        single[u]={'sims':rb,'selected':selected,'eligible':bench,'active':active_tstat(selected['nav'][:len(selected['hist'])],bench['nav'][:len(bench['hist'])])}
        quarters=[m['date'] for m in hist['monthly'] if R.is_quarter_end(m['date'])]
        scores={'CHIPS':[('moving','q50'),('moving','q75')],'IRA':[('moving_mom','q75')],'MAT':[('moving_mom','q75'),('moving_mom','q50')],'EU':[('composite','q75'),('moving_mom','q50')]}[u]
        single_launch[u]=[]
        for d in quarters:
            rr={'start':d,'hold_all':portfolio('hold','all',d)['summary']['total_return']}
            rr.update({sc+'_'+ent:portfolio(sc,ent,d)['summary']['total_return'] for sc,ent in scores})
            single_launch[u].append(rr)
    us={u:FUNDS[u] for u in ('CHIPS','IRA','MAT')};full={u:('hold','all','equal_pool') for u in us}
    first=max(indexes[u].start for u in us)
    months=[m['date'] for m in indexes['MAT'].run(*us['MAT'],start=first)['monthly']]
    blend={}; alt_launch=[]
    for d in [d for d in months if R.is_quarter_end(d)]:
        strat=sim(indexes,us,d);bench=sim(indexes,full,d)
        if d==first:
            active=active_tstat(strat['nav'],bench['nav'])
            blend={'selected':strat,'eligible':bench,'active':active,'etf':summarise(strat['dates'],strat['etf'])}
        alt_launch.append({'start':d,'months':strat['summary']['months'],'proposed':strat['summary']['total_return'],
                           'all':bench['summary']['total_return'],'etf':strat['summary']['etf_return']})
    # Flag sensitivity to archival event provenance, replaying BOTH ledgers at the common launch date.
    filtered=Index('MAT')
    relevant=[r for r in M.load_events() if r['basis']=='pilot']
    newrows=M.gate_rows('binding',events=relevant)
    filtered.inp=A.make_inputs(filtered.spec,newrows)
    filtered.inp.policy_ledgers = (M.DATA/"policy_events.csv", M.MAT/"policy_events.csv")
    with R.benchmark_of(filtered.spec):
        filtered.start,_=R.first_start(filtered.inp,'US',filtered.spec['window_start'])
    data=DatedInputs(filtered.inp,'US')
    filtered.base=MovingCriteria(data,filtered.setup.inception,filtered.setup.tax)
    filtered.pillars=S.PillarCriteria(filtered.base,S.PillarData(filtered.inp,'US',data))
    d=filtered.start
    mix={}
    for n,z in [('full',indexes['MAT']),('pilot',filtered)]:
        for label,cfg in [('chosen',FUNDS['MAT']),('all',('hold','all','equal_pool'))]:
            rr=sim({'MAT':z},{'MAT':cfg},d)
            mix[n+'_'+label]=rr['summary']
    (work/'proposals.json').write_text(json.dumps({'individual':single,'individual_launch':single_launch,
          'us':blend,'us_launch':alt_launch,'mat_verified_source_subset':mix},indent=1))
    print('Matched all 26 equity and control paths at every NAV with the cap disabled.')
    for u,d in single.items(): print(u,d['selected']['summary'])
    print('New combined fund',blend['selected']['summary'],'active',blend['active'])
if __name__=='__main__':regstats()

