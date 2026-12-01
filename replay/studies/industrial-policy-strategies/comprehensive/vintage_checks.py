"""Attribute return changes with the historical and corrected decision registers, all other inputs fixed."""
import csv
import sys
from pathlib import Path

from issuer_replay import BASKET, HEADLINE, model, single, universe, combined, common_start, clear_cache
from data import hac, risk

HERE = Path(__file__).resolve().parent

def compare_vintages(output):
    current = model.records
    old = model.E.load_events(HERE / "review-history/materials-decisions-af7d79e.csv")
    updated = {r["project"]: r for r in current if r["tier"]=="binding" and r["ticker"] in ("FLNC","ULBI")}
    tax_dates = [updated.get(r["project"],r) if r["tier"]=="binding" else r for r in old]
    rows=[]
    try:
        for vintage,register in [("af7d79e",old),("two_credit_disclosures",tax_dates),("current",current)]:
            model.records=register
            model.index.cache_clear()
            clear_cache()
            for policy in ("IRA wider","MAT","fixed","fixed comparison stock rules"):
                if policy=="IRA wider":
                    start=universe("IRA","binding").start
                    a,b=[single("IRA","binding",rule,start) for rule in (HEADLINE["IRA"],BASKET)]
                elif policy=="fixed comparison stock rules":
                    start=common_start("binding")
                    a,b=[combined("binding",start,eligible=eligible) for eligible in (False,True)]
                else:
                    a,b=[model.replay(policy,variant) for variant in ("base","eligible")]
                nav=[r["nav"] for r in a];basket=[r["nav"] for r in b]
                rows.append(dict(vintage=vintage,portfolio=policy,start=a[0]["date"],end=a[-1]["date"],
                                 months=len(a)-1,net=nav[-1]/100-1,basket=basket[-1]/100-1,
                                 paired_t=hac(nav,basket),drawdown=risk(nav)))
    finally:
        model.records=current
        model.index.cache_clear()
        clear_cache()
    with output.open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)

if __name__=="__main__":
    compare_vintages(Path(sys.argv[1]))
