"""Exact sensitivity to relabelling independently generated controls; preserve each policy across cases."""
from itertools import permutations, product
from pathlib import Path
import csv

from formal_five import CASES, DRAWS, MODELS, OUT
from formal_results import comparison
from seven_pilot import dump


if __name__=="__main__":
    rows=list(csv.DictReader((OUT/"episodes.csv").open(encoding="utf-8-sig")))
    permutations3=list(permutations(DRAWS))
    result=[]
    for scope in ("original","with_recovery"):
        scores={(r["task"],r["model"],r["arm"],r["case"],int(r["draw"])):
                float(r["score"]) if r["score"] and (scope=="with_recovery" or r["recovery"]=="False") else None for r in rows}
        for t,cases in CASES.items():
            counts=[]
            for m in MODELS:
                qualifying=0
                for direct,generic in product(permutations3,repeat=2):
                    passed=0
                    for case in cases:
                        vals=[scores[t,m,"targeted",case,i] for i in DRAWS]
                        contrasts=[comparison(t,vals,[scores[t,m,arm,case,i] for i in order])
                                   for arm,order in (("direct",direct),("generic",generic))]
                        passed+=int(all(c["joint"]>=2 and c["median_gain"]>0 for c in contrasts))
                    qualifying+=int(passed>=2)
                counts.append(qualifying)
            a,b,c=counts
            total=a*b*(36-c)+a*(36-b)*c+(36-a)*b*c+a*b*c
            result.append(dict(scope=scope,task=t,qualifying_by_model=dict(zip(MODELS,counts)),
                               qualifying_relabellings=total,total_relabellings=36**3))
    dump(OUT/"pairing_sensitivity.json",result)
    print([(r["scope"],r["task"],r["qualifying_relabellings"]) for r in result])
