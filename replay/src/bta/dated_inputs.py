"""Dated replacements for the fixed inputs of the article's scores.

The article's criteria (src/bta/criteria.py) read most of their inputs from single numbers
per company that never change during the backtest (the article says they were "estimated
by an AI for each company"), plus market constants: a flat 8% WACC and synthetic analyst
targets. This module rebuilds every input for which dated data exist. Everything is used
only once it is public before the review's information cut-off, the first day of the
review month (the replication engine's convention).

Input                  Dated source                                            Starts
P1a drawn / awarded    cumulative grant payments disclosed by the company       INTC, TSM only
                       (data/dated_inputs/disbursements.csv) over the dated
                       award in force (grants plus loans, as in the article)
P1b cost of capital    10-year government yield + adjusted beta x implied       every review
                       equity risk premium (CAPM; see `wacc`)
P1c capex actual/plan  capital expenditure of the latest published fiscal year   2nd vendor year
                       over the year before ("plan" = last year's run rate)
P1e track              share of the last five published fiscal years with        every review
                       positive operating income
P1e consist            1 - coefficient of variation of capex / revenue over the  3rd vendor year
                       last five published fiscal years (at least three)
P1f rev                revenue of the latest published fiscal year, converted    every review
                       to the region's currency at the fiscal year-end rate
P2  award, type        the decisions in force (events.awarded_in_force); the     every review
                       type is read from the decision (`support_type`)

Sources
  vendor statements    vendor/replication/data/vendor/<ticker>_{income-statement,
                       cash-flow-statement}.txt (StockAnalysis, captured 15 Sep 2026,
                       fiscal years 2021 onwards; fiscal 2020 revenue from the vendor's own
                       growth line). Each fiscal year is used from the publication date of
                       the same year's dated record in the replication data, else from its
                       period end + 180 days (the replication engine's own floor).
  materials companies  data/materials/investment.csv: capex and revenue from the SEC filings,
                       each figure from the filing date of the annual report that first carried it
  annual records       the replication's dated annual records (operating income)
  yields               FRED GS10 (US) and IRLTLT01DEM156N (Germany), monthly averages,
                       each used two months later; FRED EXTAUS for TSMC's Taiwan dollars
  premium              Damodaran's implied equity risk premium at the start of each year,
                       usable from February
  prices               monthly prices in the replication data; market SPY (US) or VGK in
                       euros (Europe); 60 monthly returns to the last month-end before the
                       cut-off (at least 36), Blume-adjusted
"""
import bisect
import csv
import datetime as dt
import math
import re
import statistics

from .events import active
from .paths import DATA, VENDOR

MONTHS = {m: i+1 for i, m in enumerate(('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug',
                                        'Sep', 'Oct', 'Nov', 'Dec'))}
FRESHNESS = 550          # days; the replication engine's limit for an annual report
FLOOR = 180              # days after period end, when no dated record exists for that year
TRACK_YEARS, MIN_TRACK = 5, 3
CONSIST_YEARS, MIN_CONSIST = 5, 3
BETA_MONTHS, MIN_BETA = 60, 36
BLUME = (0.67, 0.33)     # adjusted beta = 0.67 x estimate + 0.33 (Blume 1975; Bloomberg's default)
MARKET = {'US': 'SPY', 'EU': 'VGK'}
RATE = {'US': 'GS10', 'EU': 'IRLTLT01DEM156N'}
BASE = {'US': 'USD', 'EU': 'EUR'}
FX_SERIES = {'CHF': 'DEXSZUS', 'DKK': 'DEXDNUS', 'NOK': 'DEXNOUS'}   # units per USD


def cutoff_of(date):
    return date[:7]+'-01'


def _num(x):
    x = x.strip().replace(',', '')
    if x in ('', '-'):
        return None
    if x.endswith('%'):
        return float(x[:-1])/100
    return float(x)


def _year_month(label):
    m = re.fullmatch(r"([A-Z][a-z]{2}) '(\d{2})", label.strip())
    return (2000+int(m.group(2)), MONTHS[m.group(1)]) if m else None


def month_end(ym):
    y, m = ym
    nxt = dt.date(y+(m == 12), m % 12+1, 1)
    return nxt-dt.timedelta(days=1)


def parse_statement(path):
    """Fiscal-year columns of one vendor statement.

    Returns (currency or None, {row name: {(year, month): value}}). The trailing-twelve-month
    column is dropped; the first occurrence of a row name is kept.
    """
    text = path.read_text(encoding='utf-8')
    m = re.search(r'(?:Financials in millions|Millions) ([A-Z]{3})', text)
    currency = m.group(1) if m else None
    rows, labels, cols = {}, None, None
    for line in text.splitlines():
        bits = [b.strip() for b in line.split('|')]
        if len(bits) < 2:
            continue
        name = re.sub(r'^cite\d+†', '', re.sub('[\ue000-\uf8ff]', '', bits[0])).strip()   # capture artefacts
        if name == 'Fiscal Year':
            labels, cols = bits[1:], None
            continue
        if name == 'Period Ending' and labels:
            cols = [(lab, _year_month(e)) for lab, e in zip(labels, bits[1:])]
            continue
        if cols is None or name == '---':
            continue
        if len(bits)-1 != len(cols) or name in rows:
            continue
        try:
            values = [_num(b) for b in bits[1:]]
        except ValueError:
            continue
        rows[name] = {ym: v for (lab, ym), v in zip(cols, values) if lab.startswith('FY') and ym}
    return currency, rows


def vendor_years(ticker, vendor=None):
    """Revenue and capital expenditure per fiscal year from the vendor statements
    (the summary page for revenue where the income statement was not captured).

    [{'ym': (year, month), 'revenue': float|None, 'capex': float|None, 'derived': bool}],
    oldest first, plus the reporting currency. Capex is a positive amount. One year before
    the first column, revenue is derived from the vendor's growth line (capex unknown).
    """
    root = (vendor or VENDOR)/'data'/'vendor'
    inc, cf = root/f'{ticker}_income-statement.txt', root/f'{ticker}_cash-flow-statement.txt'
    currency, income = parse_statement(inc) if inc.is_file() else (None, {})
    cash = parse_statement(cf)[1] if cf.is_file() else {}
    revenue, growth = income.get('Revenue', {}), income.get('Revenue Growth', {})
    overview = root/f'{ticker}_overview.txt'
    if not revenue and overview.is_file():          # income statement not captured: summary page
        other, summary = parse_statement(overview)
        currency = currency or other
        revenue, growth = summary.get('Revenue Revenue Growth', {}), summary.get('Revenue Growth', {})
    capex = cash.get('Capital Expenditures', {})
    years = sorted(set(revenue) | set(capex))
    out = [dict(ym=ym, revenue=revenue.get(ym), capex=abs(capex[ym]) if capex.get(ym) is not None else None,
                derived=False) for ym in years]
    first = out[0] if out else None
    g = growth.get(first['ym']) if first else None
    if first and first['revenue'] is not None and g is not None and g > -1:
        y, m = first['ym']
        out.insert(0, dict(ym=(y-1, m), revenue=first['revenue']/(1+g), capex=None, derived=True))
    return out, currency


def read_filed_years(path=None):
    """Capex and revenue of the materials companies by fiscal year, each figure from the filing
    date of the annual report that first carried it (scripts/build_materials_investment.py).
    A year is published once its capex is filed; its revenue counts from its own filing date."""
    path = path or DATA/'materials'/'investment.csv'
    out = {}
    if not path.is_file():
        return out
    for r in csv.DictReader(path.open(encoding='utf-8')):
        if r['capex'] == '':
            continue                                   # years with revenue only feed nothing here
        out.setdefault(r['ticker'], []).append(dict(
            ym=(int(r['period_end'][:4]), int(r['period_end'][5:7])), period_end=r['period_end'],
            capex=float(r['capex']), revenue=float(r['revenue']) if r['revenue'] else None, derived=False,
            available=r['capex_filed'], revenue_available=r['revenue_filed'] or '9999-12-31',
            dated_by='SEC filing date', currency=r['capex_unit']))
    for ys in out.values():
        ys.sort(key=lambda y: y['period_end'])
    return out


def read_rates(path=None):
    rates = {}
    for r in csv.DictReader((path or DATA/'dated_inputs'/'rates.csv').open(encoding='utf-8')):
        rates.setdefault(r['series'], {})[r['month']] = float(r['value'])
    return rates


def read_erp(path=None):
    return {int(r['year']): float(r['implied_erp_pct'])/100
            for r in csv.DictReader((path or DATA/'dated_inputs'/'erp.csv').open(encoding='utf-8'))}


def read_disbursements(path=None):
    rows = list(csv.DictReader((path or DATA/'dated_inputs'/'disbursements.csv').open(encoding='utf-8')))
    for r in rows:
        r['cumulative_received_m'] = float(r['cumulative_received_m'])
        assert r['public_date'] >= r['received_by'] or r['received_by'][:7] <= r['public_date'][:7], r
        assert r['source_url'].startswith('https://'), r
    return rows


def shift_month(month, n):
    y, m = int(month[:4]), int(month[5:7])
    k = y*12+m-1+n
    return f'{k//12:04d}-{k % 12+1:02d}'


def support_type(decision, grant, loan):
    """Support type read from a decision: guarantee, tax credit, loan or grant."""
    text = decision.lower()
    if 'guarantee' in text:
        return 'guarantee'
    if 'credit' in text:
        return 'tax_credit'
    if loan > 0 and grant <= 0:
        return 'loan'
    return 'grant'


class DatedInputs:
    """Dated inputs for the companies of one region, read from one replication input set."""

    def __init__(self, inp, region, vendor=None, rates=None, erp=None, disbursements=None, filed=None):
        self.inp, self.region = inp, region
        self.rates = read_rates() if rates is None else rates
        self.erp_by_year = read_erp() if erp is None else erp
        self.payments = read_disbursements() if disbursements is None else disbursements
        self.records, self.years, self.currency = {}, {}, {}
        self.filed = read_filed_years() if filed is None else filed
        tickers = [t for t, u in inp.universe.items() if u['region'] == region]
        for t in tickers:
            recs = {}
            for r in inp.annual:
                if r['ticker'] == t and r['period_type'] == 'annual':
                    if r['period_end'] not in recs or r['availability_date'] < recs[r['period_end']]['availability_date']:
                        recs[r['period_end']] = r
            self.records[t] = sorted(recs.values(), key=lambda r: r['period_end'])
            dates = {}
            for r in self.records[t]:
                ym = (int(r['period_end'][:4]), int(r['period_end'][5:7]))
                dates[ym] = min(dates.get(ym, r['availability_date']), r['availability_date'])
            years, currency = vendor_years(t, vendor)
            if not years and t in self.filed:              # materials companies: SEC filings
                years = [dict(y) for y in self.filed[t]]
                currency = currency or years[-1]['currency']
            if currency is None and self.records[t]:
                currency = self.records[t][-1]['currency']
            self.currency[t] = currency
            for y in years:
                if 'available' in y:
                    continue
                y['period_end'] = month_end(y['ym']).isoformat()
                if y['ym'] in dates:
                    y['available'], y['dated_by'] = dates[y['ym']], 'replication record'
                else:
                    y['available'] = (month_end(y['ym'])+dt.timedelta(days=FLOOR)).isoformat()
                    y['dated_by'] = f'period end + {FLOOR} days'
            self.years[t] = years
        self._beta = {}

    # accounts ---------------------------------------------------------------------------
    def published(self, ticker, date):
        """Vendor fiscal years public before the cut-off, oldest first; [] if the latest is
        older than the replication engine's freshness limit."""
        cutoff = cutoff_of(date)
        ys = [y for y in self.years.get(ticker, []) if y['available'] < cutoff]
        if not ys or (dt.date.fromisoformat(date)-dt.date.fromisoformat(ys[-1]['period_end'])).days > FRESHNESS:
            return []
        return ys

    def capex_followthrough(self, ticker, date):
        """(capex of the latest published year, capex of the year before) or None."""
        ys = [y for y in self.published(ticker, date) if y['capex'] is not None]
        if len(ys) < 2 or ys[-1]['ym'] != self.published(ticker, date)[-1]['ym']:
            return None
        a, b = ys[-1], ys[-2]
        gap = (dt.date.fromisoformat(a['period_end'])-dt.date.fromisoformat(b['period_end'])).days
        if not 330 <= gap <= 400 or b['capex'] <= 0:
            return None
        return a['capex'], b['capex']

    def capex_consistency(self, ticker, date):
        """1 - coefficient of variation of capex / revenue over the latest published years."""
        cutoff = cutoff_of(date)
        ys = [y for y in self.published(ticker, date) if y['capex'] is not None and y['revenue']
              and y.get('revenue_available', y['available']) < cutoff]
        ys = ys[-CONSIST_YEARS:]
        if len(ys) < MIN_CONSIST:
            return None
        x = [y['capex']/y['revenue'] for y in ys]
        mean = statistics.mean(x)
        if mean <= 0:
            return None
        return max(0.0, min(1.0, 1-statistics.stdev(x)/mean))

    def revenue(self, ticker, date):
        """Latest published revenue in the region's currency (millions), or None."""
        cutoff = cutoff_of(date)
        ys = [y for y in self.published(ticker, date) if y['revenue'] is not None
              and y.get('revenue_available', y['available']) < cutoff]
        if not ys:
            return None
        y = ys[-1]
        return y['revenue']*self.fx_to_base(self.currency[ticker], y['period_end'])

    def fx_to_base(self, currency, date):
        base = BASE[self.region]
        if currency == base:
            return 1.0
        if currency == 'TWD':
            assert base == 'USD'
            return 1/self.rates['EXTAUS'][date[:7]]
        usd = 1.0 if currency == 'USD' else 1/self._fx(FX_SERIES[currency], date)   # USD per unit
        return usd if base == 'USD' else usd/self._fx('DEXUSEU', date)

    def _fx(self, series, date):
        days = self.inp.fx_dates[series]
        i = bisect.bisect_right(days, date)-1
        assert i >= 0 and (dt.date.fromisoformat(date)-dt.date.fromisoformat(days[i])).days <= 7, (series, date)
        return self.inp.fx[series][days[i]]

    def track(self, ticker, date):
        """Share of the last five published fiscal years with positive operating income."""
        cutoff = cutoff_of(date)
        recs = [r for r in self.records.get(ticker, []) if r['availability_date'] < cutoff][-TRACK_YEARS:]
        if len(recs) < MIN_TRACK:
            return None
        return sum(float(r['operating_income']) > 0 for r in recs)/len(recs)

    # cost of capital --------------------------------------------------------------------
    def risk_free(self, date):
        """10-year government yield, monthly average two months before the review month."""
        return self.rates[RATE[self.region]][shift_month(date[:7], -2)]/100

    def premium(self, date):
        """Implied equity risk premium at the start of the year, usable from February."""
        year = int(date[:4]) if date[5:7] >= '02' else int(date[:4])-1
        return self.erp_by_year[year]

    def beta(self, ticker, date):
        """Slope of monthly returns on the market over the 60 months to the last month-end
        before the cut-off (at least 36). None when too few."""
        key = ticker, date
        if key in self._beta:
            return self._beta[key]
        market, region, cutoff = MARKET[self.region], self.region, cutoff_of(date)
        ends = [d for d in sorted(self.inp.prices[market]) if d < cutoff][-(BETA_MONTHS+1):]
        xs, ys = [], []
        for a, b in zip(ends, ends[1:]):
            if shift_month(a[:7], 1) != b[:7]:
                continue
            try:
                y = self.inp.price(ticker, b, region)/self.inp.price(ticker, a, region)-1
                x = self.inp.price(market, b, region)/self.inp.price(market, a, region)-1
            except (ValueError, KeyError):
                continue
            xs.append(x)
            ys.append(y)
        value = None
        if len(xs) >= MIN_BETA:
            mx, my = statistics.mean(xs), statistics.mean(ys)
            value = sum((x-mx)*(y-my) for x, y in zip(xs, ys))/sum((x-mx)**2 for x in xs)
        self._beta[key] = value
        return value

    def wacc(self, ticker, date, market_beta=False):
        """CAPM cost of capital: risk-free + adjusted beta x premium; beta 1 when it cannot
        be estimated, or for every company when `market_beta`.
        Returns (rate, beta used, beta estimated?)."""
        b = None if market_beta else self.beta(ticker, date)
        used = 1.0 if b is None else BLUME[0]*b+BLUME[1]
        return self.risk_free(date)+used*self.premium(date), used, b is not None

    # subsidies --------------------------------------------------------------------------
    def disbursed(self, ticker, date):
        """Cumulative payments disclosed before the cut-off (millions), or None."""
        cutoff = cutoff_of(date)
        rows = [r for r in self.payments if r['ticker'] == ticker and r['public_date'] < cutoff]
        if not rows:
            return None
        return max(rows, key=lambda r: (r['public_date'], r['cumulative_received_m']))['cumulative_received_m']

    def support(self, rows, ticker, date):
        """(award in force in millions, support type or 'none') from the dated decisions.

        Latest decision per project, as events.awarded_in_force; the type is that of the
        largest project (ties: the latest decision)."""
        latest = {}
        for r in active(rows, ticker, date):
            if r['tier'] in ('programme', 'indirect'):
                continue
            if r['project'] not in latest or r['public_date'] > latest[r['project']]['public_date']:
                latest[r['project']] = r
        if not latest:
            return 0.0, 'none'
        amount = sum(r['grant_m']+r['loan_m'] for r in latest.values())
        top = max(latest.values(), key=lambda r: (r['grant_m']+r['loan_m'], r['public_date']))
        return amount, support_type(top['decision'], top['grant_m'], top['loan_m'])
