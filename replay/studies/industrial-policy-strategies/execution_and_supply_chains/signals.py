from pathlib import Path
from functools import lru_cache
from datetime import date,timedelta
import json, calendar, statistics
W=Path(__file__).resolve().parent
ledger=json.loads((W/'ledger.json').read_text())
unit_panel=json.loads((W/'enphase.json').read_text())
def mnum(d):return int(d[:4])*12+int(d[5:7])-1
def shifted(n):
    y,m=divmod(n,12)
    return f'{y:04d}-{m+1:02d}-01'
@lru_cache(None)
def value(variant,t,date_,lag=0):
    # Information is fixed for the quarter. The first of the review month is excluded.
    q=mnum(date_)
    q=q-((q+1)%3)-lag
    cutoff=shifted(q)
    rs=[r for r in ledger if r['date']<cutoff]
    issuer=[r for r in rs if r['ticker']==t]
    recent=[r for r in issuer if mnum(r['date'])>=q-12]
    def recent_kind(*k):return int(any(r['kind'] in k for r in recent))
    if variant in ('units_presence','units_change'):
        if t!='ENPH':return 0.
        reports=[r for r in unit_panel if r['date']<cutoff]
        if len(reports)<2 or any(r['us_microinverter_shipments'] is None for r in reports[-2:]):return 0.
        if variant=='units_presence':return 1.
        a,b=[r['us_microinverter_shipments'] for r in reports[-2:]]
        return (b>a)-(b<a)
    if variant=='network_archive':
        # Only contemporaneously compiled entries could have entered an as-run archive book.
        return min(1.,len({r['project'] for r in recent if r['kind'] in ('edge_core','edge_external') and r['compiled_date']<cutoff})/2)
    if variant=='execution_archive':
        # The retained positive supplier and execution corpora were assembled after the experiment.
        return 0.
    if variant in ('network','both_ends','network_core'):
        kinds={'edge_core'} if variant=='network_core' else {'edge_core','edge_external'}
        counterparts={r['project'] for r in recent if r['kind'] in kinds}
        if variant=='both_ends':counterparts|={r['ticker'] for r in rs if r['kind'] in kinds and r['project']==t and mnum(r['date'])>=q-12}
        return min(1.,len(counterparts)/2)
    forplan={}
    for r in sorted(issuer,key=lambda a:a['date']):
        if r['kind'] in ('plan','delay','operating','opening'):forplan[r['project']]=r
    plan=int(any(r['kind'] in ('plan','delay') and r['when'] and 0<=mnum(r['when'])-q<=12 for r in forplan.values()))
    ops=recent_kind('operating')
    schedule=max(-1,min(1,ops-recent_kind('delay')))
    pairs=[]
    for r in recent:
        if r['kind']!='operating':continue
        plans=sorted((p for p in issuer if p['project']==r['project'] and p['kind'] in ('plan','delay') and p['date']<r['date']),key=lambda p:p['date'])
        if not plans or not plans[-1]['when']:continue
        # Public operating confirmation is a conservative upper bound on start. TSM reports the actual quarter separately.
        actual='2024-12-31' if r['when']=='2024-Q4' else r['date']
        pairs.append(1 if actual<=plans[-1]['when'] else -1)
    ontime=max(-1,min(1,sum(pairs)))
    c=recent_kind('capacity');o=recent_kind('output');p=recent_kind('milestone')
    execution=(plan+schedule+c+o+p)/5
    vals={'plan':plan,'operating':ops,'schedule':schedule,'on_time':ontime,'capacity':c,'output':o,'milestone':p,
          'receipts':recent_kind('receipts','milestone'),'execution':execution}
    if variant=='all_cues':return (execution+value('network',t,date_,lag))/2
    return vals[variant]

