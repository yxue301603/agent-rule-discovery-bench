"""Build the confirmatory tables from archived episodes, including technical failures."""
import csv
import hashlib
import json
from collections import Counter
from statistics import median
from formal_five import AMENDED,ARMS,CASES,DRAWS,MODELS,OUT,protocol
from formal_results import gain,write_csv
from replication_design import BUDGET,SOURCE_TESTS
from seven_pilot import read,dump

def rows(name):
    with (OUT/name).open(encoding="utf-8-sig",newline="") as f: return list(csv.DictReader(f))

def main():
    assert AMENDED
    protocol()
    episodes=rows("episodes.csv")
    assert len(episodes)==972
    index={(r["task"],r["case"],r["model"],r["arm"],int(r["draw"])):r for r in episodes}
    assert len(index)==len(episodes)
    budget=[]
    raw=[]
    movie=[]
    for task,cases in CASES.items():
        for case in cases:
            subset=[r for r in episodes if (r["task"],r["case"])==(task,case)]
            starts=set()
            balances=set()
            available=0
            baseline=None
            for r in subset:
                if not r["trace"]: continue
                rec=read(OUT/r["trace"].replace(chr(92), "/"))
                init=rec["initial"]
                starts.add(hashlib.sha256(json.dumps(init,sort_keys=True,separators=(",",":")).encode()).hexdigest())
                balances.add(init["left"])
                available+=1
                if r["status"]=="complete": assert rec["remaining"]==0 and rec["score"] is not None
                if task=="movielens":
                    value=rec["diagnostics"]["item_mean_ndcg"]
                    assert baseline is None or value==baseline
                    baseline=value
            assert len(starts)==len(balances)==1 and len(subset)==36
            expected=sum(BUDGET[task][1:])
            assert balances=={expected},(case,balances,expected)
            budget.append(dict(task=task,case=case,available=available,attempted=len(subset),
                               initial_sha256=starts.pop(),initial_remaining=expected))
            for scope in ("original","with_recovery"):
                for m in MODELS:
                    for a in ARMS:
                        vs=[r for r in subset if r["arm"]==a and r["model"]==m and r["score"]
                            and (scope=="with_recovery" or r["recovery"]=="False")]
                        scores=[float(r["score"]) for r in vs]
                        raw.append(dict(scope=scope,task=task,case=case,model=m,arm=a,
                                        valid=len(vs),median=median(scores) if scores else None,
                                        scored_draws=",".join(r["draw"] for r in vs)))
                if task=="movielens":
                    vs=[float(r["score"]) for r in subset if r["arm"] in ARMS and r["score"]
                        and (scope=="with_recovery" or r["recovery"]=="False")]
                    movie.append(dict(scope=scope,case=case,public_mean=baseline,valid=len(vs),
                                      wins=sum(v>baseline for v in vs),ties=vs.count(baseline)))
    transfer=[]
    for task,policies in SOURCE_TESTS.items():
        for _,_,old in policies:
            branch=old.split("/")[1]
            for case in CASES[task]:
                dest=OUT/"transfer"/task/branch
                a,b=(read(dest/(case+"-"+label+".json")) for label in ("intact","ablated"))
                assert a["initial"]==b["initial"] and a["code_sha256"]!=b["code_sha256"]
                x,y=a["score"],b["score"]
                delta=gain(task,x,y) if x is not None and y is not None else None
                transfer.append(dict(task=task,branch=branch,case=case,intact=x,ablated=y,
                                     favorable_delta=delta,delta_percent=100*delta/abs(y) if delta is not None and y else None,
                                     intact_status=a["status"],ablated_status=b["status"],
                                     changed_steps=sum(u["x"]!=v["x"] for u,v in zip(a["actions"],b["actions"]))))
    write_csv("budget_audit.csv",budget)
    write_csv("native_scores.csv",raw)
    write_csv("source_pairs.csv",transfer)
    write_csv("movie_baseline.csv",movie)
    summary=read(OUT/"summary.json")
    endpoints={}
    for scope in ("original","with_recovery"):
        fresh={t:[r for r in summary if r["scope"]==scope and r["task"]==t] for t in CASES}
        findings={}
        for task in ("macro","wfg"):
            good=[c for c in CASES[task] if sum((r["favorable_delta"] or 0)>0 for r in transfer
                                               if r["task"]==task and r["case"]==c)>=2]
            passing=[r["model"] for r in fresh[task] if r["information_cases"]>=2]
            findings[task]=dict(passing_source_cases=good,source_pass=len(good)>=2,
                                fresh_feedback_models=passing,fresh_feedback_pass=len(passing)>=(2 if task=="wfg" else 1))
        for task in ("bbob","movielens"):
            passing=[r["model"] for r in fresh[task] if r["passing_cases"]>=2]
            findings[task]=dict(prompt_models=passing,prompt_pass=len(passing)>=2)
        endpoints[scope]=findings
    dump(OUT/"confirmatory_endpoints.json",endpoints)

if __name__=="__main__": main()
