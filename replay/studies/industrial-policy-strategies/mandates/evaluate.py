"""Evaluate the proposed indexes against matched controls, using the later purchase rule."""
from pathlib import Path
import os, sys, csv, json, math
from functools import lru_cache
from collections import defaultdict

work = Path(__file__).resolve().parent
repo = work.parents[2]
os.environ.setdefault('REPLICATION_REPO', str(repo/'vendor'/'replication'))
sys.path[:0] = [str(repo/'src'), str(repo/'scripts')]
import run_scored_entry as S
from bta import materials as M
from bta.engine import Rules, run_protocol, benchmarks
from bta.stats import summarise, active_tstat
from bta.protocol import percentile
R = S.R

class Index:
    def __init__(self, name, materials_ledger=None):
        materials_ledger = materials_ledger or M.MAT/"policy_events.csv"
        self.name = name
        self.region = 'EU' if name == 'EU' else 'US'
        if name in ('MAT','ALL'):
            self.setup = S.MV.Setup(name, 'binding', materials_events=M.load_events(materials_ledger))
            self.spec, self.inp, self.start = self.setup.spec, self.setup.inp, self.setup.start
            base = self.setup.criteria()
            data = self.setup.dated
            self.mark = False
        else:
            self.setup = None
            baskets = S.load_baskets()
            self.spec = S.universe_spec(baskets,name)
            with R.benchmark_of(self.spec):
                rows = S.gate_rows(self.region,'binding',events=S.load_events(),baskets=baskets)
                self.inp = R.universe_inputs(self.spec, rows)
                self.start, _ = R.first_start(self.inp,self.region,self.spec['window_start'])
            kw = S.DI.Dated().kw('dated_inputs',self.inp,self.region)
            data = kw['dated']
            base = S.Criteria(self.region,self.spec,self.inp.universe,**kw)
            self.mark = True
        self.inp.policy_ledgers = (M.DATA/"policy_events.csv", materials_ledger)
        self.base = base
        self.pillars = S.PillarCriteria(base,S.PillarData(self.inp,self.region,data))

    @lru_cache(None)
    def run(self, score, entry, scheme, start=None):
        init = start or self.start
        rules = Rules(hold_all=True, scheme=scheme) if score == 'hold' else Rules(filter_score=score, scheme=scheme, **S.ENTRY[entry])
        criteria = self.pillars if score == 'moving_mom' else self.base
        if score == 'hold' and scheme != 'p3':
            criteria = None
        with R.benchmark_of(self.spec):
            data = run_protocol(self.inp, self.region, self.spec, criteria, rules, init, R.COST[self.region], self.mark)
        if score != 'hold':
            S.check_purchases(data, rules)
        return data

    def etfs(self, data):
        with R.benchmark_of(self.spec):
            if self.mark:
                return benchmarks(self.inp,self.region,self.spec,data)['mix']
            return S.MV.etf_mix(self.inp,self.spec,data['dates'])

def targets(data):
    weights = defaultdict(dict)
    for h in data['holdings']:
        if h['ticker'] != 'CASH':
            assert h['weight'] > 0
            weights[h['date']][h['ticker']] = h['weight']
    return weights

def brief(data):
    cols = ['start','end','total_return','max_drawdown_monthly','min_holdings',
      'max_holdings','final_holdings','max_weight','total_cost_NAV_units','total_traded_NAV_units',
      'exits','reentries','mean_cash_weight','monthly_vol_annualized']
    return {k:data['summary'][k] for k in cols}

def validate(runs):
    """Compare monthly paths of known selections including matched hold controls."""
    raw=list(csv.DictReader((repo/'results/scored_entry/summary.csv').open()))
    levels=list(csv.DictReader((repo/'results/scored_entry/levels.csv').open()))
    checks=[]
    for name, grp, mode, score, entry, actual_scheme, scheme in [
        ('CHIPS','dated_inputs','dated_inputs','moving','q50','p3','pillar 3'),
        ('CHIPS','dated_inputs','dated_inputs','composite','q75','p3','pillar 3'),
        ('IRA','dated_inputs','dated_inputs','composite','q50','p3','pillar 3'),
        ('IRA','added_pillars','article','moving_mom','q75','p3','pillar 3'),
        ('EU','dated_inputs','dated_inputs','composite','q75','p3','pillar 3'),
        ('MAT','added_pillars','all_us','moving_mom','q75','equal_pool','equal'),
        ('ALL','added_pillars','all_us','moving_mom','q50','equal_pool','equal')]:
        idx=runs[name]
        keys={'study':grp,'mode':mode,'universe':name,'gate':'binding','score':score,'entry':entry,'scheme':scheme}
        rs=[x for x in raw if all(x[k]==v for k,v in keys.items())]
        series=[x for x in levels if all(x[k]==v for k,v in keys.items())]
        assert len(rs)==1,keys
        scored=idx.run(score,entry,actual_scheme)
        all_names=idx.run('hold','all',actual_scheme)
        etfs=idx.etfs(scored)
        assert abs(scored['summary']['total_return']-float(rs[0]['total_return']))<1e-10,keys
        assert abs(all_names['summary']['total_return']-float(rs[0]['hold_all_return']))<1e-10,keys
        assert len(series)==len(scored['dates'])==len(etfs)
        for i,reference in enumerate(series):
            assert reference['date']==scored['dates'][i]
            for rebuilt,key in [(scored['nav'][i],'NAV'),(all_names['nav'][i],'hold_all'),(etfs[i],'etf_mix')]:
                assert abs(rebuilt-float(reference[key])) < 1e-8, (keys,i,key,rebuilt,reference[key])
        checks.append([name,grp,score,entry,len(series)])
    return checks

FUNDS = {
  'CHIPS': ('moving','q50','equal_pool'),
  'IRA': ('hold','all','equal_pool'),
  'MAT': ('moving_mom','q75','equal_pool'),
  'EU': ('hold','all','equal_basket')
}
def replay_combined(indexes, start, positions, fractions=None, cost_rate=.001):
    """Aggregate sleeve targets, then mark, trade and charge costs once per security."""
    fractions = fractions or {u:1/len(positions) for u in positions}
    assert math.isclose(sum(fractions.values()),1.0)
    sleeves={u:indexes[u].run(*cfg,start=start) for u,cfg in positions.items()}
    calendars={u:[m['date'] for m in v['monthly']] for u,v in sleeves.items()}
    dates=next(iter(calendars.values()))
    assert all(calendar==dates for calendar in calendars.values()) and dates[0]==start
    tables={u:targets(v) for u,v in sleeves.items()}
    lookup={}
    for u,table in tables.items():
        for m in table.values():
            for t in m: lookup.setdefault(t,set()).add(u)
    def px(t,d):
        versions=[indexes[u].inp.price(t,d,'US') for u in sorted(lookup[t])]
        assert all(math.isclose(versions[0],v, rel_tol=1e-10) for v in versions)
        return versions[0]
    def rebalance_one(target, current,cash):
        nxt, cash, cost, traded, _ = R.rebalance(current,cash,target,cost_rate)
        return nxt, cash, cost, traded
    values,cash={},100.0
    history,navs,totcost,total_turn=[],[],0,0
    for n,d in enumerate(dates):
        if n:
            for t in values: values[t]*=px(t,d)/px(t,dates[n-1])
        money=sum(values.values())+cash
        cum=defaultdict(float)
        exposures={}
        for u,table in tables.items():
            exposures[u]={t:fractions[u]*v for t,v in table[d].items()}
            for t,v in exposures[u].items(): cum[t]+=v
        desired={t:v for t,v in cum.items() if v>0}
        assert sum(desired.values()) <= 1+1e-10
        values, cash, cost, traded = rebalance_one(desired,values,cash)
        nav=sum(values.values())+cash
        assert abs(nav-(money-cost))<1e-9
        assert all(abs(values[t]/nav-v)<1e-9 for t,v in desired.items())
        totcost+=cost;total_turn+=traded
        navs.append(nav)
        history.append({'date':d,'nav':nav,'cost':cost,'cash':cash,'weights':dict(desired),'sleeve_weights':exposures})
    stats=summarise(dates,navs)
    return dict(summary=dict(stats,max_weight=max((max(row['weights'].values(),default=0) for row in history)),
            min_holdings=min(len(row['weights']) for row in history), max_holdings=max(len(row['weights']) for row in history),
            total_cost_NAV_units=totcost,total_traded_NAV_units=total_turn),dates=dates,nav=navs,history=history)

def balanced_etf(indexes,start,positions):
    legs={};dates=None
    for u in positions:
        idx=indexes[u];run=idx.run(*positions[u],start=start)
        ds=[m['date'] for m in run['monthly']]
        series=idx.etfs(run)[:len(ds)]
        assert len(ds)==len(series)
        if dates: assert dates==ds
        dates=ds;legs[u]=series
    return R.mix_path(legs,[{u:1/len(positions) for u in positions}]*(len(dates)-1))

def main():
    indexes={u:Index(u) for u in list(FUNDS)+['ALL']}
    # The uncapped comparison targets were published on the earlier materials ledger.
    reference_indexes = dict(indexes)
    for name in ("MAT", "ALL"):
        reference_indexes[name] = Index(name, M.MAT/"policy_events_af7d79e.csv")
    checks=validate(reference_indexes)
    full={};individual_launch={}
    for u,(score,entry,scheme) in FUNDS.items():
        idx=indexes[u]
        chosen=idx.run(score,entry,scheme)
        e=idx.etfs(chosen)
        ds=chosen['dates']
        c=idx.run('hold','all',scheme)
        variants=[('hold','all')]+[(s,q) for s in ('moving','moving_mom') for q in ('q50','q75')]
        if u!='MAT': variants+=[('composite','q50'),('composite','q75')]
        full[u]={'main':brief(chosen),'benchmark':e[-1]/100-1,'variants':{},'count_by_month':[(m['date'],m['Covered'],m['Holdings']) for m in chosen['monthly']],
            'first_weights':targets(chosen)[ds[0]],'highest_weight':max((h for h in chosen['holdings'] if h['ticker']!='CASH'),key=lambda h:h['weight']),
            'holdings_history':targets(chosen)}
        for s,q in variants:
            run=idx.run(s,q,scheme)
            full[u]['variants'][s+'_'+q]=brief(run)
        starts=[m['date'] for m in chosen['monthly'] if R.is_quarter_end(m['date'])]
        variants_launch = [(score,entry),('hold','all')] if u in ('CHIPS','MAT') else [('moving_mom','q75' if u=='IRA' else 'q50'),('hold','all')]
        if u=='CHIPS':variants_launch.append(('moving','q75'))
        if u=='MAT':variants_launch.append(('moving_mom','q50'))
        if u=='EU':variants_launch.append(('composite','q75'))
        individual_launch[u]=[]
        for d in starts:
            rns={s+'_'+q:idx.run(s,q,scheme,start=d)['summary']['total_return'] for s,q in variants_launch}
            individual_launch[u].append({'start':d,**rns})
    us={u:FUNDS[u] for u in ('CHIPS','IRA','MAT')}
    base={u:('hold','all','equal_pool') for u in us}
    first=max(indexes[u].start for u in us)
    first_run=indexes['MAT'].run(*us['MAT'],start=first)
    common=[d for d in first_run['dates'] if R.is_quarter_end(d)]
    combined={}; launches=[]
    for d in common:
        strat=replay_combined(indexes,d,us);broad=replay_combined(indexes,d,base)
        etf=balanced_etf(indexes,d,us)
        assert len(strat['nav'])==len(broad['nav'])==len(etf)
        # A single-sleeve calculation must replicate the underlying simulation at every close.
        if d==first:
            for u in us:
                for cfg in (us[u],base[u]):
                    mono=replay_combined(indexes,d,{u:cfg})
                    ref=indexes[u].run(*cfg,start=d)
                    assert all(abs(a-b)<1e-8 for a,b in zip(mono['nav'],ref['nav']))
            stats=active_tstat(strat['nav'],broad['nav'])
            combined={'proposed':strat,'eligible':broad,'etf':etf,
                      'etf_stats':summarise(strat['dates'],etf),'active':stats,
                      'single':{u:brief(indexes[u].run(*cfg,start=d)) for u,cfg in us.items()}}
        launches.append({'start':d,'periods':len(etf)-1,'strategy':strat['nav'][-1]/100-1,
                        'all':broad['nav'][-1]/100-1,'etf':etf[-1]/100-1})
    obj={'funds':full,'individual_launch':individual_launch,'combined':combined,'launches':launches,'reproduced':checks}
    (work/'simulations.json').write_text(json.dumps(obj,indent=1))
    print('Validated stored paths',checks)
    for u in FUNDS:
        f=full[u]
        print(u, f['main'], f['benchmark'],'first weights',f['first_weights'])
        print('Variants',[(k,round(100*x['total_return'],1),round(100*x['max_drawdown_monthly'],1)) for k,x in f['variants'].items()])
        print('Launches',individual_launch[u])
    print('Combined',combined['proposed']['summary'],combined['eligible']['summary'],combined['etf_stats'],combined['active'])
    print('Combined launches',launches)

if __name__=='__main__':
    main()

