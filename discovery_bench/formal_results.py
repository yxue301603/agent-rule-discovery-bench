"""Rebuild per-episode scores and paired comparisons from the frozen formal run."""
import csv
from collections import Counter
from itertools import product
from statistics import median

from formal_five import ARMS, CASES, DRAWS, MODELS, OUT, folder
from seven_pilot import dump, read


def write_csv(name,rows):
    with (OUT/name).open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def gain(task,x,y):
    return x-y if task in ("lcbench","ioh","movielens","wfg","gset") else y-x


def comparison(task,left,right):
    diffs=[]
    counts=Counter()
    for x,y in zip(left,right):
        if x is None or y is None:
            counts["both_missing" if x is None and y is None else "loss_missing" if x is None else "win_missing"]+=1
        else:
            d=gain(task,x,y)
            diffs.append(d)
            counts["win" if d>0 else "loss" if d<0 else "tie"]+=1
    return {k:counts[k] for k in ("win","tie","loss","win_missing","loss_missing","both_missing")} | {
        "joint":len(diffs),"median_gain":median(diffs) if diffs else None}


def main():
    rows=[]
    scores={}
    primary={}
    coverage=[]
    for t,m,a,r in product(CASES,MODELS,ARMS,DRAWS):
        d=folder(t,m,a,r)
        pol=d/"policy.json"
        initial_failed=(d/"failure-2.json").exists()
        code_hash=None
        if pol.exists():
            import hashlib
            obj=read(pol)
            code_hash=hashlib.sha256(obj["code"].encode()).hexdigest()
        coverage.append(dict(task=t,model=m,arm=a,draw=r,generated=pol.exists(),recovery=bool(initial_failed and pol.exists()),
                             first_failed=(d/"failure-1.json").exists(),primary_failed=initial_failed,
                             code_sha256=code_hash))
        for case in CASES[t]:
            normal=None
            for mask in ([False,True] if a=="targeted" else [False]):
                p=d/(case+("-masked" if mask else "")+".json")
                if pol.exists():
                    assert p.exists(),p
                    rec=read(p)
                    assert rec["code_sha256"]==code_hash
                else:
                    assert initial_failed,d
                    rec={"status":"generation_failure","score":None,"diagnostics":{},"actions":[]}
                if not mask:
                    normal=rec
                steps=[i+1 for i,(u,v) in enumerate(zip(normal["actions"],rec["actions"])) if u["x"]!=v["x"]]
                label="masked" if mask else a
                scores[t,m,label,r,case]=rec["score"]
                primary[t,m,label,r,case]=None if initial_failed else rec["score"]
                rows.append(dict(task=t,model=m,arm=label,draw=r,case=case,status=rec["status"],score=rec["score"],
                                 steps=len(rec["actions"]),initial=rec.get("initial_score"),partial_best=rec.get("best_legal_score"),
                                 remaining=rec.get("remaining"),first_changed=steps[0] if steps else None,changed_steps=len(steps),
                                 energy=rec["diagnostics"].get("energy_kwh"),discomfort=rec["diagnostics"].get("discomfort_Kh"),
                                 feasible_count=rec["diagnostics"].get("feasible_count"),regret_pp=rec["diagnostics"].get("regret_pp"),
                                 error=rec.get("error"),recovery=initial_failed and pol.exists(),trace=str(p.relative_to(OUT)) if pol.exists() else None))
    write_csv("episodes.csv",rows)
    write_csv("draws.csv",coverage)
    strata=[]
    stats=[]
    for source,sc in [("with_recovery",scores),("original",primary)]:
        for t,m in product(CASES,MODELS):
            passed=[]
            useful=[]
            n_by_condition=Counter()
            allscores={a:[] for a in [*ARMS,"masked"]}
            for case in CASES[t]:
                vals={a:[sc[t,m,a,r,case] for r in DRAWS] for a in allscores}
                for a,x in vals.items():
                    allscores[a].extend(x)
                    n_by_condition[a]+=sum(i is not None for i in x)
                cmp={a:comparison(t,vals["targeted"],vals[a]) for a in ("direct","generic","masked")}
                good=all(cmp[a]["joint"]>=2 and cmp[a]["median_gain"]>0 for a in ("direct","generic"))
                passed.append(good)
                useful.append(cmp["masked"]["win"]>=2)
                for a,c in cmp.items():
                    strata.append(dict(scope=source,task=t,model=m,case=case,contrast="targeted-"+a,**c,
                                       positive_for_both_controls=good,information_wins_at_least_two=useful[-1],
                                       targeted_scores=str(vals["targeted"]),comparison_scores=str(vals[a])))
            stats.append(dict(scope=source,task=t,model=m,passing_cases=sum(passed),information_cases=sum(useful),
                              completed=dict(n_by_condition),contrasts={a:comparison(t,allscores["targeted"],allscores[a]) for a in ("direct","generic","masked")}))
    write_csv("comparisons.csv",strata)
    dump(OUT/"summary.json",stats)
    print("Independent slots",len(coverage),"records",len(rows),"completed",Counter(r["status"] for r in rows))


if __name__=="__main__":
    main()
