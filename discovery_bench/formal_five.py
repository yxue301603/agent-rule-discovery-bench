"""Frozen three-draw, three-CLI comparison. Run from the project root."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import os
from pathlib import Path
import random
import time

from seven_pilot import ARMS, COMMON, GENERIC, HERE, MODELS, TASKS, dump, generate, read

OUT = Path(os.environ.get("FORMAL_FIVE_OUT", HERE / "formal_five_20261129")).resolve()
CASES = {
    "macro": ["adaptec1", "bigblue4", "superblue1"],
    "boptest": ["winter-day6", "winter-day39", "winter-day55"],
    "bbob": ["f8-i71", "f9-i72", "f21-i73"],
    "cec": ["C05", "C12", "C21"],
    "lcbench": ["airlines", "covertype", "vehicle"],
}
SEEDS = {case: 31100+i for i,case in enumerate(c for cases in CASES.values() for c in cases)}
DRAWS = (1,2,3)
TEXT = {
    "macro": TASKS["macro"], "boptest": TASKS["boptest"],
    "bbob":"Minimize an unknown scalar function on [-5,5]^3. Return one array of three coordinates per call. Six evaluations are given; 18 more are allowed. Score: lowest observed objective.",
    "lcbench":"Maximize validation accuracy at epoch 50. There are 12 anonymous configurations. An action [id,epoch] advances id (0..11) to an integer epoch at most 50, strictly beyond its observed prefix. Pay only the additional epochs; all intermediate accuracies become visible as {x:[id,epoch],y:accuracy}. Each starts at epoch 4; 110 additional epochs are available. Only completed epoch-50 configurations qualify. The highest observed epoch-50 validation accuracy wins.",
    "cec":"Minimize an unknown objective subject to two unknown inequalities. Return a length-30 vector with coordinates in [-s.data.bound,s.data.bound]. y={f,g}, where feasible means both g values <=0. Best feasible f wins. One random initial point and 60 extra queries.",
}
MECHANISM = {
 "macro":"Keep best observation, histogram and coordinates; permute the remaining wirelengths deterministically.",
 "bbob":"Keep best observation, histogram and coordinates; permute the remaining objective values deterministically.",
 "cec":"Expose only the sign of each constraint residual, preserving objective and observed feasibility.",
 "lcbench":"Flatten each observed curve to its latest value, retaining every configuration's current accuracy, epochs and available budget.",
 "boptest":"Permute past commands, keeping all sensor measurements, current state and time order.",
}

EXTENSION=os.environ.get("FORMAL_PANEL")=="extension"
REPLICATION=os.environ.get("FORMAL_PANEL") in ("replication","replication-final")
AMENDED=os.environ.get("FORMAL_PANEL")=="replication-final"
if REPLICATION:
    import replication_design as replication
    import formal_extension_design as ext
    CASES=replication.CASES
    TEXT={**TEXT,**ext.TEXT}
    MECHANISM={t:{**MECHANISM,**ext.MECHANISM}[t] for t in CASES}
    EXTRA_HINTS=ext.EXTRA_HINTS
    OUT=Path(os.environ.get("FORMAL_REPLICATION_OUT",HERE/"replication_20261130")).resolve()
    SEEDS={case:53100+i for i,case in enumerate(c for cases in CASES.values() for c in cases)}
    if AMENDED:
        BASE_SEEDS=SEEDS.copy()
        CASES={**CASES,"gset":[c+"-induced90" for c in replication.CASES["gset"]]}
        SEEDS.update({c:BASE_SEEDS[c.split("-")[0]] for c in CASES["gset"]})
if EXTENSION:
    from formal_extension_design import CASES, TEXT, MECHANISM, EXTRA_HINTS
    OUT=Path(os.environ.get("FORMAL_EXT_OUT",HERE/"formal_extension_20261129")).resolve()
    SEEDS={case:42100+i for i,case in enumerate(c for cases in CASES.values() for c in cases)}

def protocol():
    hints=read(HERE/"benchmark_hints.json")
    direction={t:hints[t]["en"] for t in CASES if t in hints}
    direction["cec"]="Consider locally modelling the active constraint boundaries from observed signed residuals. Decide whether and how to use the model to find better feasible points."
    common=COMMON
    if EXTENSION or REPLICATION:
        direction.update(EXTRA_HINTS)
        common=common.replace("two unseen episodes","three unseen episodes")
    prompts={t:{a:"\n".join(filter(None,[common+" Keep your JavaScript compact.",TEXT[t],
                                                   {"direct":"","generic":GENERIC,"targeted":direction[t]}[a]]))
                for a in ARMS} for t in CASES}
    design=dict(cases=CASES,seeds=SEEDS,models=MODELS,draws=list(DRAWS),prompts=prompts,
                first_valid_generation=True,max_generation_attempts=2,generation_order_seed=911301,
                primary="Complete feasible episode beats failure; two failures tie separately. Compare terminal scores on jointly completed episodes, pairing model, draw index and instance. Draw indices block independent draws, not common model random seeds.",
                stability="For each task/CLI/case compare targeted with EACH control on at least 2 jointly completed draws, median signed paired gain strictly positive versus each. Call prompt lift stable when at least 2 of 3 cases pass for at least 2 of 3 CLIs. Separately require matching code and a beneficial same-policy observation intervention on >=2 of 3 draws on >=2 cases of a CLI to attribute repeatable information use; do not infer a specific formula solely from an intervention.",
                interventions=MECHANISM, intervention_subjects="all targeted policies; deterministic; offline and outside primary comparisons")
    if REPLICATION:
        design.update(tiers=replication.GROUPS,budgets=replication.BUDGET,criteria=replication.CRITERIA,
                      source_tests={k:[list(v) for v in rows] for k,rows in replication.SOURCE_TESTS.items()})
        if AMENDED:
            design.update(cases=replication.CASES,seeds=BASE_SEEDS)
            assert read(OUT/"gset_amendment.json")["new_cases"]==CASES["gset"]
    if (OUT/"protocol.json").exists():
        assert read(OUT/"protocol.json")==design
    else:
        dump(OUT/"protocol.json",design)
    return prompts

def folder(task,model,arm,draw):
    return OUT/"runs"/task/model/arm/str(draw)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["freeze","generate","evaluate","audit"])
    p.add_argument("--tasks",nargs="+",choices=CASES,default=list(CASES))
    p.add_argument("--models",nargs="+",choices=MODELS,default=list(MODELS))
    p.add_argument("--arms",nargs="+",choices=ARMS,default=ARMS)
    p.add_argument("--draws",nargs="+",type=int,choices=DRAWS,default=DRAWS)
    p.add_argument("--keys",type=Path)
    p.add_argument("--workers",type=int,default=1)
    p.add_argument("--ready",action="store_true")
    p.add_argument("--follow",action="store_true",help="Evaluate policies as they arrive, including terminal failures.")
    args=p.parse_args()
    prompts=protocol()
    if args.mode=="freeze":
        return
    jobs=[(t,m,a,r) for t in args.tasks for m in args.models for a in args.arms for r in args.draws]
    random.Random(911301).shuffle(jobs)
    def run(job):
        t,m,a,r=job
        d=folder(*job)
        if args.mode=="generate":
            return generate(d,m,prompts[t][a],args.keys)
        if not (d/"policy.json").exists():
            if args.ready or (d/"failure-2.json").exists():
                return "no policy"
            raise FileNotFoundError(d)
        if EXTENSION or (REPLICATION and t in ext.CASES):
            from formal_extension_env import score, audit
        else:
            from formal_five_env import score, audit
        obj=read(d/"policy.json")
        assert obj["prompt"]==prompts[t][a] and obj["requested_model"]==MODELS[m]
        digest=hashlib.sha256(obj["code"].encode()).hexdigest()
        for case in CASES[t]:
            for masked in ([False,True] if a=="targeted" else [False]):
                path=d/(case+("-masked" if masked else "")+".json")
                if args.mode=="evaluate" and not path.exists():
                    result=score(t,case,obj["code"],masked)
                    result["code_sha256"]=digest
                    audit(t,case,result)
                    dump(path,result)
                else:
                    result=read(path)
                    assert result["code_sha256"]==digest
                    if args.mode=="audit":
                        audit(t,case,result)
        return "checked"
    if args.follow:
        if args.mode!="evaluate":
            p.error("--follow is for local evaluation")
        while jobs:
            done=[]
            for job in jobs:
                d=folder(*job)
                if (d/"policy.json").exists() or (d/"failure-2.json").exists():
                    print(*job,run(job),flush=True)
                    done.append(job)
            jobs=[j for j in jobs if j not in done]
            if jobs and not done:
                time.sleep(5)
        return
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures={pool.submit(run,j):j for j in jobs}
        for f in as_completed(futures):
            print(*futures[f],f.result(),flush=True)

if __name__=="__main__":
    main()
