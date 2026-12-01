"""Return statistics, with the same definitions as the replication engine's summary."""
import datetime as dt
import math
import statistics


def years_between(start, end):
    return (dt.date.fromisoformat(end)-dt.date.fromisoformat(start)).days/365.2425


def summarise(dates, navs, end_date=None, end_nav=None, base=100.0):
    """Total return, CAGR, annualised monthly volatility and monthly maximum drawdown.

    `dates`, `navs` are month-end levels after trading; `end_date`, `end_nav` an optional
    later daily mark. Returns are measured from `base`, the value before the first trade,
    so the cost of the initial purchase counts. Volatility and drawdown use complete
    months only. These are the replication engine's definitions.
    """
    end_date = end_date or dates[-1]
    end_nav = navs[-1] if end_nav is None else end_nav
    years = years_between(dates[0], end_date)
    rets = [b/a-1 for a, b in zip(navs, navs[1:])]
    vol = statistics.stdev(rets)*math.sqrt(12) if len(rets) > 1 else 0.0
    peak, dd = base, 0.0
    for v in navs:
        peak = max(peak, v)
        dd = min(dd, v/peak-1)
    total = end_nav/base-1
    return dict(start=dates[0], end=end_date, years=years, total_return=total,
                CAGR=(1+total)**(1/years)-1 if years > 0 else 0.0,
                monthly_vol_annualized=vol, max_drawdown_monthly=dd, months=len(rets))


def active_tstat(navs, bench):
    """t-statistics of the mean monthly log active return.

    Returns (mean, t_iid, t_newey_west, lags). Newey-West uses the Bartlett kernel with
    floor(4 x (n/100)^(2/9)) lags. Fewer than 12 months returns empty values.
    """
    x = [math.log(b/a)-math.log(d/c) for a, b, c, d in zip(navs, navs[1:], bench, bench[1:])]
    n = len(x)
    if n < 12:
        return dict(mean_monthly_active='', t_iid='', t_nw='', nw_lags='', n=n)
    mean = sum(x)/n
    e = [v-mean for v in x]
    var = sum(v*v for v in e)/(n-1)
    if var <= 0:
        return dict(mean_monthly_active=mean, t_iid='', t_nw='', nw_lags='', n=n)
    lags = int(math.floor(4*(n/100)**(2/9)))
    lrv = sum(v*v for v in e)/n
    for k in range(1, lags+1):
        gamma = sum(e[i]*e[i-k] for i in range(k, n))/n
        lrv += 2*(1-k/(lags+1))*gamma
    t_nw = mean/math.sqrt(lrv/n) if lrv > 0 else ''
    return dict(mean_monthly_active=mean, t_iid=mean/math.sqrt(var/n), t_nw=t_nw, nw_lags=lags, n=n)
