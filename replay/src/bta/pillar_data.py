"""Dated inputs of the pillars added in step 4, and the criteria that add them to a score.

Formulas: src/bta/pillars.py. Sources: the vendor statements in the replication repository for
the article's companies; for the materials companies, SEC XBRL company-concept data collected in
data/pillars/raw/sec/ plus the accounts already in data/materials/; the policy ledgers, the
disclosed CHIPS payments and data/pillars/durability_events.csv for delivery and durability; for
governance and lobbying, Lobbying Disclosure Act reports (data/pillars/raw/lda/) and EDGAR searches
for 8-K reports with Item 5.02 (data/pillars/raw/edgar_502/).
"""
import calendar
import csv
import datetime as dt
import math
import re
import statistics

from .materials import earlier_study_ledger
from . import pillars as P
from .dated_inputs import FLOOR, FRESHNESS, VENDOR, cutoff_of, month_end, parse_statement, read_disbursements
from .paths import DATA
from .scoring import tvw

SEC_DIR = DATA/'pillars'/'raw'/'sec'
CASH = ('us-gaap/CashAndCashEquivalentsAtCarryingValue', 'ifrs-full/CashAndCashEquivalents',
        'us-gaap/CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents')
EQUITY = ('us-gaap/StockholdersEquity', 'ifrs-full/Equity')
RD = ('us-gaap/ResearchAndDevelopmentExpense', 'ifrs-full/ResearchAndDevelopmentExpense')
SHARES = 'dei/EntityCommonStockSharesOutstanding'
SHELL_BEFORE = {'USAR': '2025-04-01'}     # reports filed earlier are the acquisition company's
SPLIT_FLAG = 3.0                           # share counts changing by this factor are checked
# Confirmed share consolidations, from the companies' filings and releases (data/pillars/SOURCES.md):
# ticker -> [(effective date; counts dated earlier are pre-split, new shares per old share)]
SPLITS = {'ABAT': [('2023-09-11', 1/15)], 'NB': [('2023-03-17', 1/10)],
          'ELBM': [('2022-04-13', 1/18), ('2024-12-31', 1/4)]}
DELIVERY = re.compile(r'credits? recognised|credit disclosed|tax-credit transfer', re.I)
LEDGERS = (DATA/'policy_events.csv', earlier_study_ledger())
EVENTS = DATA/'pillars'/'durability_events.csv'
PILLAR_FIELDS = ('x_fin', 'x_mom', 'x_dur', 'x_inn', 'x_hype', 'fin_runway', 'fin_solvency', 'fin_dilution',
                 'dur_events', 'inn_ratio', 'hype_h', 'src_pillars')
# Governance and lobbying (docs/METHOD.md, "Governance and lobbying"; data/pillars/SOURCES.md)
LDA_DIR = DATA/'pillars'/'raw'/'lda'
ITEM_502_DIR = DATA/'pillars'/'raw'/'edgar_502'
GOV_REGION = 'US'          # lobbying reports cover the US federal government; the European universe stays neutral
REPORT = re.compile(r'(Q[1-4]|[1-4][AT])Y?')       # quarterly reports, amendments and terminations
# Annual reports on Form 20-F or 40-F: foreign private issuers, which file neither 8-K nor Form 4
FOREIGN_ISSUERS = frozenset({'TSM', 'GFS', 'IONR', 'IPX', 'ELBM', 'NVX'})
# 8-K reports filed as the company itself only from this date (before it: the acquisition company,
# the parent, or a foreign private issuer); a review's year must lie after it
FILES_8K_FROM = {'SLDP': '2021-12-08', 'AMPX': '2022-09-14', 'GEV': '2024-04-02', 'LAC': '2025-01-01',
                 'USAR': '2025-03-13'}


def read_lda(path):
    """Quarterly lobbying reports in one company file (registrations left out): dicts with the
    block ('in-house' or 'outside'), registrant key, flag (D direct, S subcontract, I the company's
    own report seen from the outside search, X another client), quarter, amendment, amount, posted."""
    out, block = [], None
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('['):
            block = line[1:line.index(']')]
            assert block in ('in-house', 'outside'), (path, line)
            continue
        f = line.split(',')
        if block == 'in-house':
            (y, q, typ, amount, posted), reg, flag = f, '', 'D'
        else:
            y, q, typ, reg, flag, amount, posted = f
        assert flag in ('D', 'S', 'I', 'X') and _is_date(posted) and 1 <= int(q) <= 4, (path, line)
        if typ in ('RR', 'RA'):
            continue
        assert REPORT.fullmatch(typ), (path, line)
        out.append(dict(block=block, registrant=re.sub('[^A-Z0-9]', '', reg.upper())[:10], flag=flag,
                        quarter=(int(y), int(q)), amendment=typ[1] == 'A', amount=float(amount), posted=posted))
    return out


def quarters_due(cutoff, n=4):
    """The n latest calendar quarters whose reports were due (the 20th of the month after the
    quarter) before the cut-off, latest first."""
    y, q = int(cutoff[:4]), (int(cutoff[5:7])-1)//3+1
    out = []
    while len(out) < n:
        due = dt.date(y+1, 1, 20) if q == 4 else dt.date(y, 3*q+1, 20)
        if due.isoformat() < cutoff:
            out.append((y, q))
        y, q = (y-1, 4) if q == 1 else (y, q-1)
    return out


def quarter_spend(reports, quarter, cutoff):
    """Lobbying of one quarter from the reports posted before the cut-off: the company's own
    (in-house) report when there is one, as it includes what the company paid outside firms;
    otherwise the outside firms' income without subcontracts. A firm's latest amendment replaces
    its earlier reports for the quarter; two original reports by one firm are added."""
    rs = [r for r in reports if r['quarter'] == quarter and r['posted'] < cutoff]
    own = [r for r in rs if r['block'] == 'in-house']
    rs = own or [r for r in rs if r['block'] == 'outside' and r['flag'] == 'D']
    total = 0.0
    for reg in sorted({r['registrant'] for r in rs}):
        xs = sorted((r for r in rs if r['registrant'] == reg), key=lambda r: (r['posted'], r['amendment']))
        amended = [r for r in xs if r['amendment']]
        total += amended[-1]['amount'] if amended else sum(r['amount'] for r in xs)
    return total


def read_item_502(path):
    """({accession: filing date} of the 8-K reports with Item 5.02 in one company file, amendments
    and exhibits left out; the first day the file's searches cover)."""
    out, starts = {}, []
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('['):
            starts.append(re.search(r'startdt=(\d{4}-\d{2}-\d{2})', line).group(1))
            continue
        date, form, items, accession = line.split(',')
        assert _is_date(date), (path, line)
        if form == '8-K' and '5.02' in items.split(';'):
            out[accession] = date
    assert starts, path
    return out, min(starts)


def _date(s):
    return dt.date.fromisoformat(s)


def _is_date(s):
    return bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', s))


def read_sec(path):
    """{concept: [fact, ...]} from one company file; a concept recorded as absent maps to []."""
    out, concept, unit = {}, None, 'USD'
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith('['):
            concept = line[1:line.index(']')]
            out.setdefault(concept, [])
            unit = 'USD'
            continue
        if line.startswith('#'):
            m = re.search(r'unit (\w+)', line)
            unit = m.group(1) if m else unit
            continue
        f = line.split(',')
        if len(f) == 4:
            fact = dict(start=None, end=f[0], val=float(f[1]), unit=unit, form=f[2], filed=f[3])
        elif len(f) == 5 and _is_date(f[1]):
            fact = dict(start=f[0], end=f[1], val=float(f[2]), unit=unit, form=f[3], filed=f[4])
        elif len(f) == 5:
            fact = dict(start=None, end=f[0], val=float(f[1]), unit=f[2], form=f[3], filed=f[4])
        elif len(f) == 6:
            fact = dict(start=f[0], end=f[1], val=float(f[2]), unit=f[3], form=f[4], filed=f[5])
        else:
            raise ValueError((path, line))
        assert _is_date(fact['end']) and _is_date(fact['filed']), (path, line)
        out[concept].append(fact)
    return out


def month_ends_before(cutoff, n):
    """The n month-ends before the cut-off, latest first."""
    d = _date(cutoff)-dt.timedelta(days=1)
    out = []
    for _ in range(n):
        out.append(d.isoformat())
        d = d.replace(day=1)-dt.timedelta(days=1)
    return out


class Value:
    """A figure and the date it became public."""
    __slots__ = ('val', 'available')

    def __init__(self, val, available):
        self.val, self.available = val, available


class PillarData:
    """Every dated input of the added pillars for one replication input set and region."""

    def __init__(self, inp, region, dated, vendor=None, sec_dir=None, events=None, ledgers=None, lda_dir=None,
                 item_502_dir=None):
        self.inp, self.region, self.D = inp, region, dated
        self.vendor = (vendor or VENDOR)/'data'/'vendor'
        self.sec_dir = sec_dir or SEC_DIR
        self.years, self.source, self.dilution_flags = {}, {}, []
        self.lda, self.item_502 = {}, {}
        for t, u in inp.universe.items():
            if u['region'] != region:
                continue
            years = self._vendor_years(t)
            if years:
                self.source[t] = 'vendor'
            elif (self.sec_dir/f'{t}.txt').is_file():
                years = self._sec_years(t)
                self.source[t] = 'sec'
            else:
                self.source[t] = 'none'
            self.years[t] = sorted(years, key=lambda y: y['period_end'])
            if region == GOV_REGION:
                lda, i502 = (lda_dir or LDA_DIR)/f'{t}.txt', (item_502_dir or ITEM_502_DIR)/f'{t}.txt'
                if lda.is_file():
                    self.lda[t] = read_lda(lda)
                if i502.is_file() and t not in FOREIGN_ISSUERS:
                    self.item_502[t] = read_item_502(i502)
        self.events = self._events(events or EVENTS, ledgers or getattr(inp, "policy_ledgers", LEDGERS))
        self.cache = {}

    # accounts -------------------------------------------------------------------------------
    def _vendor_years(self, t):
        bs, cf, inc = (self.vendor/f'{t}_{k}.txt' for k in ('balance-sheet', 'cash-flow-statement', 'income-statement'))
        if not bs.is_file():
            return []
        currency, b = parse_statement(bs)
        c = parse_statement(cf)[1] if cf.is_file() else {}
        i = parse_statement(inc)[1] if inc.is_file() else {}
        if not b.get('Total Assets'):
            return []
        captured = bool(i.get('Revenue') or i.get('Operating Income'))
        dates = {y['ym']: y['available'] for y in self.D.years.get(t, []) if 'available' in y}
        out = []
        for ym in sorted(b['Total Assets']):
            end = month_end(ym)
            avail = dates.get(ym, (end+dt.timedelta(days=FLOOR)).isoformat())
            g = lambda rows, k: rows.get(k, {}).get(ym)
            rd = g(i, 'Research & Development')
            out.append(dict(
                period_end=end.isoformat(), available=avail, currency=currency or self.D.currency.get(t),
                cash=g(b, 'Cash & Equivalents'), equity=g(b, "Shareholders' Equity"), assets=g(b, 'Total Assets'),
                shares=g(b, 'Total Common Shares Outstanding'), bvps=g(b, 'Book Value Per Share'),
                ocf=g(c, 'Operating Cash Flow'), capex=abs(g(c, 'Capital Expenditures'))
                if g(c, 'Capital Expenditures') is not None else None,
                rd=(abs(rd) if rd is not None else 0.0) if captured else None, values={}))
        return out

    def _sec_years(self, t):
        facts = read_sec(self.sec_dir/f'{t}.txt')
        shell = SHELL_BEFORE.get(t, '0000')
        accounts = [r for r in csv.DictReader((DATA/'materials'/'accounts_annual.csv').open(encoding='utf-8'))
                    if r['ticker'] == t and r['panel'] == 'materials_sec_annual']
        invest = {r['period_end']: r for r in csv.DictReader((DATA/'materials'/'investment.csv').open(encoding='utf-8'))
                  if r['ticker'] == t and r['capex']}
        rd_absent = all(not facts.get(k) for k in RD)
        out = []
        for a in sorted(accounts, key=lambda r: r['period_end']):
            if a['availability_date'] < shell:
                continue
            end, avail, cur = a['period_end'], a['availability_date'], a['currency']
            scale = 1e6 if a['unit'] == 'millions' else 1.0

            def pick(concepts, duration=False):
                for k in concepts:
                    xs = [f for f in facts.get(k, []) if f['end'] == end and f['unit'] == cur
                          and f['filed'] >= shell and (not duration or f['start'])]
                    if xs:
                        f = min(xs, key=lambda f: f['filed'])
                        val = f['val']
                        if duration:
                            days = (_date(f['end'])-_date(f['start'])).days+1
                            val *= 365/days if days < 300 else 1.0
                        return Value(val, max(f['filed'], avail))
                return None
            inv = invest.get(end)
            capex = (Value(float(inv['capex']), inv['capex_filed']) if inv and inv['capex_unit'] == cur else None)
            ocf = (Value(float(a['operating_cash_flow'])*scale, avail) if a['operating_cash_flow'] not in ('', None)
                   else None)
            assets = Value(float(a['total_assets'])*scale, avail) if a['total_assets'] else None
            rd = pick(RD, duration=True)
            if rd is None and assets is not None:          # no R&D fact for the year: zero R&D
                rd = Value(0.0, avail)
            lo, hi = (_date(avail)-dt.timedelta(days=7)).isoformat(), (_date(avail)+dt.timedelta(days=7)).isoformat()
            sh = [f for f in facts.get(SHARES, []) if lo <= f['filed'] <= hi and f['filed'] >= shell]
            shares = Value(min(sh, key=lambda f: (f['filed'], f['form']))['val'], avail) if sh else None
            cover = min(sh, key=lambda f: (f['filed'], f['form']))['end'] if sh else None
            out.append(dict(period_end=end, available=avail, currency=cur, cover=cover, rd_absent=rd_absent,
                            values=dict(cash=pick(CASH), equity=pick(EQUITY), assets=assets, ocf=ocf, capex=capex,
                                        rd=rd, shares=shares)))
        return out

    def published(self, t, date):
        """Annual records public before the cut-off, oldest first, or [] when the latest is stale."""
        cutoff = cutoff_of(date)
        ys = [y for y in self.years.get(t, []) if y['available'] < cutoff]
        if not ys or (_date(date)-_date(ys[-1]['period_end'])).days > FRESHNESS:
            return []
        return ys

    def get(self, y, k, cutoff):
        """A field of an annual record, if public before the cut-off."""
        if y['values']:
            v = y['values'].get(k)
            return v.val if v is not None and v.available < cutoff else None
        return y.get(k)

    def split_factor(self, t, cover):
        """Shares of today's basis per share counted on the cover date (confirmed consolidations)."""
        f = 1.0
        for date, ratio in SPLITS.get(t, []):
            if cover < date:
                f *= ratio
        return f

    def shares(self, t, y, cutoff):
        s = self.get(y, 'shares', cutoff)
        if s is None or self.source[t] != 'sec':
            return s
        return s*self.split_factor(t, y.get('cover') or y['period_end'])

    # pillars --------------------------------------------------------------------------------
    def financing(self, t, date):
        cutoff = cutoff_of(date)
        ys = self.published(t, date)
        if not ys:
            return P.financing(*[None]*7)
        y = ys[-1]
        g = lambda k: self.get(y, k, cutoff)
        prior = None
        if len(ys) > 1:
            gap = (_date(y['period_end'])-_date(ys[-2]['period_end'])).days
            if 330 <= gap <= 400:
                prior = self.shares(t, ys[-2], cutoff)
        now = self.shares(t, y, cutoff)
        if now and prior and not 1/SPLIT_FLAG <= now/prior <= SPLIT_FLAG:
            self.dilution_flags.append((t, y['period_end'], prior, now))
        return P.financing(g('cash'), g('ocf'), g('capex'), g('equity'), g('assets'), now, prior)

    def innovation(self, t, date):
        cutoff = cutoff_of(date)
        ys = self.published(t, date)
        if not ys:
            return None, None
        y = ys[-1]
        rd, assets = self.get(y, 'rd', cutoff), self.get(y, 'assets', cutoff)
        score = P.innovation(rd, assets)
        return score, (round(rd/assets, 4) if score is not None else None)

    def bvps(self, t, y, cutoff):
        """Book value per share of an annual record in the price currency, or None."""
        if self.source[t] == 'vendor':
            b = y.get('bvps')
            if b is None:
                return None
            try:
                return b*self.D.fx_to_base(y['currency'], y['period_end'])
            except (KeyError, AssertionError):
                return None
        e, s = self.get(y, 'equity', cutoff), self.shares(t, y, cutoff)
        return e/s if e is not None and s else None

    def hype(self, t, date):
        cutoff = cutoff_of(date)
        months = month_ends_before(cutoff, P.HYPE_WINDOW+1)
        ys = [y for y in self.years.get(t, []) if y['available'] < cutoff]
        if not self.published(t, date):
            return None, None
        current = ys[-1]['currency']

        def pb(m):
            usable = [y for y in ys if y['available'] <= m]
            if not usable or usable[-1]['currency'] != current:
                return None
            if (_date(m)-_date(usable[-1]['period_end'])).days > FRESHNESS:
                return None
            b = self.bvps(t, usable[-1], cutoff)
            try:
                p = self.inp.price(t, m, self.region)
            except (ValueError, KeyError):
                return None
            return p/b if b and b > 0 else None
        now = pb(months[0])
        history = [pb(m) for m in months[1:]]
        score = P.hype(now, history)
        if score is None:
            return None, None
        past = [math.log(x) for x in history if x is not None and x > 0]
        return score, round(math.log(now)-statistics.median(past), 4)

    def _events(self, path, ledgers):
        ev = {}
        for p in ledgers:
            for r in csv.DictReader(p.open(encoding='utf-8')):
                t = r['ticker']
                if not t or r['tier'] == 'programme':
                    continue
                if DELIVERY.search(r['decision']):
                    ev.setdefault(t, []).append(('delivery', r['public_date'], r['decision']))
                if 'reinstated' in r['decision'].lower():
                    ev.setdefault(t, []).append(('restoration', r['public_date'], r['decision']))
                if r['end_public_date']:
                    ev.setdefault(t, []).append(('interruption', r['end_public_date'], r['decision']+' (ended)'))
        for r in read_disbursements():
            ev.setdefault(r['ticker'], []).append(('delivery', r['public_date'], 'grant payment disclosed'))
        for r in csv.DictReader(path.open(encoding='utf-8')):
            assert r['kind'] in P.EVENT_STEP or r['kind'] == 'none', r
            assert r['source_url'].startswith('https://'), r
            if r['kind'] != 'none':
                ev.setdefault(r['ticker'], []).append((r['kind'], r['public_date'], r['event']))
        return ev

    def durability(self, t, date):
        cutoff = cutoff_of(date)
        kinds = [k for k, d, _ in self.events.get(t, []) if d < cutoff]
        return P.durability(kinds), len(kinds)

    def revenue_usd(self, t, date):
        """Revenue as in P1f (the latest published year), in dollars: the vendor statements are in
        millions, the materials companies' SEC figures in units."""
        rev = self.D.revenue(t, date)
        if rev is None:
            return None
        sec = any(y.get('dated_by') == 'SEC filing date' for y in self.D.years.get(t, []))
        return rev if sec else rev*1e6

    def lobbying_spend(self, t, date):
        """Lobbying over the four latest quarters reported before the cut-off, or None without
        a collected file (the European universe)."""
        if t not in self.lda:
            return None
        cutoff = cutoff_of(date)
        return sum(quarter_spend(self.lda[t], q, cutoff) for q in quarters_due(cutoff))

    def turnover_reports(self, t, date):
        """8-K reports with Item 5.02 filed in the twelve months before the cut-off, or None when
        the company did not file 8-K reports as itself throughout them."""
        if t not in self.item_502:
            return None
        filings, covered = self.item_502[t]
        cutoff = cutoff_of(date)
        start = f'{int(cutoff[:4])-1}{cutoff[4:]}'
        if max(FILES_8K_FROM.get(t, '0000'), covered) > start:
            return None
        return sum(start <= d < cutoff for d in filings.values())

    def governance(self, t, date):
        spend, revenue, reports = self.lobbying_spend(t, date), None, self.turnover_reports(t, date)
        if spend is not None:
            revenue = self.revenue_usd(t, date)
        score, parts = P.governance(spend, revenue, None, None, reports)
        return score, parts, spend, revenue, reports

    def pillars(self, t, date, feat):
        key = (t, date)
        if key not in self.cache:
            fin, parts = self.financing(t, date)
            inn, ratio = self.innovation(t, date)
            hype, h = self.hype(t, date)
            dur, n = self.durability(t, date)
            gov, gov_parts, spend, revenue, reports = self.governance(t, date)
            self.cache[key] = dict(fin=fin, inn=inn, hype=hype, dur=dur, fin_parts=parts, inn_ratio=ratio,
                                   hype_h=h, dur_events=n, gov=gov, gov_parts=gov_parts, gov_spend=spend,
                                   gov_revenue=revenue, gov_reports=reports)
        out = dict(self.cache[key])
        out['mom'] = P.momentum(feat)
        return out



class PillarCriteria:
    """A step-3 criteria object (Criteria with dated inputs, or MovingCriteria) plus the added
    pillars and the scores built from them (pillars.combine)."""

    def __init__(self, base, data):
        self.base, self.data = base, data

    def quarters_since(self, date):
        return self.base.quarters_since(date)

    def score(self, ticker, date, feat, rows):
        r = dict(self.base.score(ticker, date, feat, rows))
        w = tvw(self.base.quarters_since(date))
        a = w['p1']/(w['p1']+w['p2'])
        p = self.data.pillars(ticker, date, feat)
        pillars = {k: p[k] for k in P.ADDED}
        r.update(P.combine(r['p1_moving'], r['p2_moving'], a, r['moving'], pillars))
        r.update({f'x_{k}': round(P.value(v), 4) for k, v in pillars.items()})
        parts = p['fin_parts']
        r.update(fin_runway=parts['runway'] if parts['runway'] is not None else '',
                 fin_solvency=parts['solvency'] if parts['solvency'] is not None else '',
                 fin_dilution=parts['dilution'] if parts['dilution'] is not None else '',
                 dur_events=p['dur_events'], inn_ratio='' if p['inn_ratio'] is None else p['inn_ratio'],
                 hype_h='' if p['hype_h'] is None else p['hype_h'],
                 src_pillars=self.data.source.get(ticker, 'none') + ''.join(
                     f'; {k} neutral' for k, v in pillars.items() if v is None))
        r.update(P.combine_gov(r['p1_moving'], r['p2_moving'], a, r['moving'], pillars, p['gov']))
        blank = lambda v: '' if v is None else v
        r.update(x_gov=round(p['gov'], 4), **{f'gov_{k}': blank(v) for k, v in p['gov_parts'].items()},
                 gov_spend=blank(p['gov_spend']), gov_revenue=blank(p['gov_revenue']),
                 gov_reports=blank(p['gov_reports']))
        return r
