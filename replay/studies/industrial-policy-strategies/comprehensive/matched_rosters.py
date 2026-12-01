"""Compare entry or exit rules with the same candidates, dates and fee schedule."""
from issuer_replay import account, model, R
from data import hac, risk

def screened(z,score=None,entry=None,scheme='equal_pool',start=None):
    parameters=model.S.ENTRY[entry] if entry else {}
    rule=(model.Rules(filter_score=score,scheme=scheme,**parameters) if score else
          model.Rules(hold_all=True,scheme=scheme))
    with R.benchmark_of(z.spec):
        run=model.run_protocol(z.inp,z.region,z.spec,z.pillars if score else None,rule,start or z.start,R.COST[z.region],z.mark)
    targets=model.targets(run)
    return account(z.name,'binding',{r['date']:dict(targets[r['date']]) for r in run['monthly']})


def comparisons():
    rows=[]
    def record(label, strategy, basket):
        a=[r['nav'] for r in strategy]
        b=[r['nav'] for r in basket]
        d=[r['date'] for r in strategy]
        assert d==[r['date'] for r in basket]
        rows.append(dict(comparison=label,start=d[0],end=d[-1],months=len(d)-1,net_pct=a[-1]-100,
                         basket_pct=b[-1]-100,lead_pp=a[-1]-b[-1],hac_t=hac(a,b),
                         drawdown_pct=100*risk(a),basket_drawdown_pct=100*risk(b)))

    for ticker in ('','MU'):
        book,ctl=[model.replay('CHIPS',variant,drop=ticker) for variant in ('base','eligible')]
        record('CHIPS baseline'+(' excluding Micron' if ticker else ''),book,ctl)
    for ticker in ('','BE'):
        z=model.index('IRA','binding',ticker)
        ctl=screened(z)
        for label,score,entry in [('momentum exit','alone_mom',None),('operating and momentum exit','moving_mom',None),('momentum Q50','alone_mom','q50')]:
            if ticker and (score!='alone_mom' or entry is not None):
                continue
            record('IRA eight-name roster '+label+(' excluding Bloom' if ticker else ''),screened(z,score,entry),ctl)
    z=model.index('EU')
    ctl=screened(z)
    for score,entry in [('moving','q50'),('alone_mom',None)]:
        for scheme in ('equal_basket','equal_pool'):
            record('Europe '+score+' '+scheme,screened(z,score,entry,scheme),ctl)
    for pilot in (False,True):
        a,b=[model.replay('MAT',v,pilot=pilot,start='2025-03-31') for v in ('base','eligible')]
        record('March 2025 '+('16 pilot binding decisions' if pilot else 'full corrected register'),a,b)
    return rows
