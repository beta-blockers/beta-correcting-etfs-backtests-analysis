"""Reconstruct policy-rules issuers, features, stock selections and accounts.

The source report supplies rounded validation targets. No published NAV, weight
or statistic enters a stock selection or accounting decision.
"""
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
import copy
import sys

PKG = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(PKG / "execution_and_supply_chains"))
import model
from model import A, E, M, R, S, DatedInputs, MovingCriteria
from bta.protocol import percentile, apply_quarter
from bta.criteria import quarter_label
from signals import value as disclosed_signal

SCORES = ("improvement", "quality", "quality_momentum", "operating_award", "momentum", "operating_award_momentum")
HEADLINE = {"CHIPS": ("improvement", "q50"), "IRA": ("momentum", "direct"),
            "MAT": ("operating_award_momentum", "q75"), "EU": ("improvement", "q50"),
            "MAT21": ("operating_award_momentum", "q75"), "ALL": ("momentum", "direct")}

POLICIES = ("CHIPS", "IRA", "MAT", "EU")
SLEEVES = ("CHIPS", "IRA", "MAT21")
BASKET = ("quality", "hold")
OVERLAYS = ("plan", "operating", "capacity", "output", "milestone", "execution", "network")

@lru_cache(None)
def universe(policy, gate, drop="", linked=False):
    if policy in ("CHIPS", "EU") or (policy=="MAT" and not linked):
        return model.index(policy, gate, drop)
    spec = copy.deepcopy(A.specs()["MAT" if policy=="MAT" else "ALL"])
    if policy=="IRA":
        spec["baskets"]={"ira":spec["baskets"]["ira"]}
    elif policy=="MAT21":
        spec["baskets"]={k:v for k,v in spec["baskets"].items() if k not in ("ira","chips")}
    total=sum(len(v["tickers"]) for v in spec["baskets"].values())
    for group in spec["baskets"].values():
        group["budget"]=len(group["tickers"])/total
    decisions=model.records
    if linked:
        decisions=[r for r in decisions if r["basis"]=="pilot" or (r["project"],r["public_date"]) in {("abat-refinery","2023-09-06"),("abat-recycling","2024-12-18")}]
    rows=M.gate_rows(gate,events=decisions)
    if policy!="MAT":
        rows=E.gate_rows("US",gate)+rows
    inp=A.make_inputs(spec,rows,drop=drop or None)
    with R.benchmark_of(spec):
        start,_=R.first_start(inp,"US",spec["window_start"])
    inp.policy_ledgers=(M.DATA/"policy_events.csv",M.MAT/"policy_events.csv")
    dated=DatedInputs(inp,"US")
    prototype=model.index("MAT")
    base=MovingCriteria(dated,prototype.setup.inception,prototype.setup.tax)
    pillars=S.PillarCriteria(base,S.PillarData(inp,"US",dated))
    return SimpleNamespace(spec=spec,inp=inp,start=start,base=base,pillars=pillars,region="US")

@lru_cache(None)
def observations(policy, gate, drop="", linked=False):
    z=universe(policy,gate,drop,linked)
    with R.benchmark_of(z.spec):
        dates=R.calendar(z.inp,z.region,z.spec["window_start"])
    result={}
    for date in dates:
        if date<z.start:continue
        raw,_=R.covered(z.inp,z.region,date)
        row={}
        for t,f in raw.items():
            base=f["base_score"]
            score=dict(quality=base,
                       improvement=(base+f["trend_rank"])/2 if f["trend_available"] else base,
                       quality_momentum=(base+f["momentum_rank"])/2 if f["momentum_available"] else base,
                       momentum=f["momentum_rank"] if f["momentum_available"] else .5)
            if R.is_quarter_end(date):
                details=z.pillars.score(t,date,f,z.inp.gate_rows)
                score.update(operating_award=details["moving"],operating_award_momentum=details["moving_mom"],
                             momentum=details["alone_mom"])
            row[t]=score
        result[date]=row
    return result

@lru_cache(None)
def weights(policy,gate,score,entry,start,drop="",linked=False):
    panel=observations(policy,gate,drop,linked)
    held=set();exited={};streak={};last_pass={};out={}
    # The three financial-statement variants use the replication engine's one-to-nine
    # stock bounds. This binds in the materials sensitivity grid.
    vendor_rule = R.RecoveryExitPolicy("single") if entry!="hold" and score in SCORES[:3] else None
    for date,obs in panel.items():
        if date<start:continue
        covered=set(obs)
        held.intersection_update(covered)
        if vendor_rule is not None:
            scored = {t: {"score": v[score]} for t,v in obs.items()}
            held, *_ = vendor_rule.select(scored, held, entry, R.is_quarter_end(date), 1, 9, date)
        elif R.is_quarter_end(date):
            if entry=="hold":
                held=covered.copy()
            elif len(obs)>=4:
                scores={t:r[score] for t,r in obs.items()}
                q25=percentile(list(scores.values()),.25)
                if entry=="direct":
                    quarter = quarter_label(date)
                    newcomers = covered-held-exited.keys()
                    decision = apply_quarter(quarter,scores,held,exited,streak,last_pass)
                    for ticker in decision.exits:
                        exited[ticker] = quarter
                    for ticker in decision.reentries:
                        del exited[ticker]
                    streak = {t:n for t,n in decision.watches.items() if t in exited}
                    last_pass.update(decision.pass_quarters)
                    held = (held-set(decision.exits)) | newcomers | set(decision.reentries)
                else:
                    buy=percentile(list(scores.values()),int(entry[1:])/100)
                    held={t for t in held if scores[t]>q25}|{t for t in covered if scores[t]>buy}
        raw_weights={}
        if held:
            top=set()
            if score in SCORES[:3] and entry!="hold" and len(obs)>=4:
                q75=percentile([v[score] for v in obs.values()],.75)
                top={t for t in held if obs[t][score]>=q75}
            raw_weights={t:1/len(held)+(.015 if t in top else 0.) for t in sorted(held)}
            total=sum(raw_weights.values())
            raw_weights={t:w/total for t,w in raw_weights.items()}
        out[date]=raw_weights
    return out

@lru_cache(None)
def single(policy, gate, rule, start, *, drop="", linked=False, overlay="", fee_multiple=1):
    score, entry = rule
    target = weights(policy, gate, score, entry, start, drop, linked)
    return account(policy, gate, target, R.COST[universe(policy,gate).region]*fee_multiple,
                   overlay=overlay)

def budgets(rule, date):
    if rule == "fixed":
        return [1/3]*3
    if rule == "D75":
        return [.25]*3
    if rule != "R6":
        raise ValueError(rule)
    target = model.study.budgets(rule, model.study.signals(date))
    return [target[k] for k in ("CHIPS", "IRA", "MAT")]

def common_start(gate):
    return max(universe(k,gate).start for k in SLEEVES)

def combined(gate, start, *, eligible=False, allocation="fixed", overlay="", account_start=None, fee_multiple=1):
    """Hold the net sleeves and charge outer turnover at 10 bp of gross sleeve trades."""
    legs = [single(k,gate,BASKET if eligible else HEADLINE[k],start,overlay=overlay,fee_multiple=fee_multiple)
            for k in SLEEVES]
    dates = [r["date"] for r in legs[0]]
    assert all([r["date"] for r in book] == dates for book in legs)
    j = dates.index(account_start or start)
    old_budget = budgets(allocation,dates[j])
    reserve = 1-sum(old_budget)
    rate = .001*fee_multiple
    if j:
        entry = [100/(1+rate*sum(leg[j]["weights"].values())) for leg in legs]
    else:
        entry = [leg[0]["nav"] for leg in legs]
    nav = 100*reserve + sum(w*a for w,a in zip(old_budget,entry))
    out = []
    for i in range(j,len(dates)):
        date = dates[i]
        target = budgets(allocation,date)
        outer_fee = 0.
        if i > j:
            marked = [w*nav*book[i]["nav"]/book[i-1]["nav"] for w,book in zip(old_budget,legs)]
            pre = sum(marked)+reserve*nav
            outer_fee = rate*sum(abs(actual-w*pre) for actual,w in zip(marked,target))
            nav = pre-outer_fee
        holdings = {}
        for weight,book in zip(target,legs):
            for ticker,share in book[i]["weights"].items():
                assert ticker not in holdings, ("duplicate across policy sleeves",ticker)
                holdings[ticker] = weight*share
        out.append(dict(date=date,nav=nav,weights=holdings,cash=nav*(1-sum(holdings.values())),
                        outer_fee=outer_fee,observed=any(book[i]["observed"] for book in legs)))
        old_budget,reserve = target,1-sum(target)
    return out

def clear_cache():
    for f in (single,weights,observations,universe,model.index):
        f.cache_clear()

def account(policy,gate,book,fee=None,overlay=""):
    z=universe(policy,gate)
    if fee is None:fee=R.COST[z.region]
    values={};cash=100.;out=[];last_date=None
    for date,raw in book.items():
        if last_date:
            for t in list(values):
                values[t]*=z.inp.price(t,date,z.region)/z.inp.price(t,last_date,z.region)
                if t=="EDF.PA" and date=="2023-06-30":cash+=values.pop(t)
        signal = {t:disclosed_signal(overlay,t,date) for t in raw} if overlay else {}
        tilted = {t:w*(1+.25*signal.get(t,0)) for t,w in raw.items()}
        mass = sum(tilted.values())
        target = {t:min(.35,w/mass) for t,w in tilted.items()} if mass else {}
        values,cash,cost,traded,_=R.rebalance(values,cash,target,fee/10000)
        out.append(dict(date=date,nav=cash+sum(values.values()),weights=target,cash=cash,fee=cost,traded=traded,observed=any(signal.values())))
        last_date=date
    return out
