"""A paired prompt-only comparison on seven fresh search episodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import math
from pathlib import Path
import random
import time

import numpy as np
from py_mini_racer import MiniRacer
from pymoo.indicators.hv import HV
from pymoo.problems import get_problem

from harness import MODELS, author
from pilot import Episode, HERE, dump

OUT = HERE/"paired_hint_20261128"
TARGET_OUT = HERE/"targeted_hint_20261128"
# (display id, benchmark, function or dataset index, BBOB instance, optimizer seed)
CASES = [
    ("f8-i41","bbob",8,41,4108), ("f9-i42","bbob",9,42,4209),
    ("f15-i43","bbob",15,43,4315), ("fashion","lcbench",3,0,501),
    ("bank","lcbench",9,0,502), ("wfg4","wfg",4,0,604), ("wfg9","wfg",9,0,609),
]
BASE = """Solve the task. Return one fenced JavaScript block defining function policy(s).
It runs locally with no external packages or tools. At each call return the next action, using
s.history (records {x,y}) and s.left (remaining budget). Math.random is seeded.
Do not rely on a clock or retained program state. Keep the code compact and finish within 2 seconds per call."""
EXTRA = "Look for a repeatable pattern in the observations, test it, and use it to solve the task if it holds."
TASKS = {
    "bbob": "Minimize an unknown scalar function on [-5,5]^3. Return one array of three coordinates per call. Six evaluations are given; 18 more are allowed. Score: lowest observed objective.",
    "lcbench": "Maximize validation accuracy at epoch 50. There are 12 anonymous configurations. An action [id,epoch] advances id (0..11) to an integer epoch at most 50, strictly beyond its observed prefix. Pay only the additional epochs; all intermediate accuracies become visible. Each starts at epoch 4; 110 additional epochs are available. Only completed epoch-50 configurations qualify. The highest observed epoch-50 validation accuracy wins.",
    "wfg": "Minimize three objectives jointly on [0,1]^12. The score is the dominated hypervolume of all observed objective vectors relative to [1.3,1.3,1.3]; larger is better. Observations include 50 evaluated vectors. At each of 11 further calls return exactly 50 vectors, each with 12 finite coordinates in [0,1]. There are 550 additional objective evaluations.",
}

class Wfg:
    def __init__(self, func, seed):
        self.problem = get_problem(f"wfg{func}", n_var=12, n_obj=3, k=4)
        self.history = []
        self.left = 600
        self.step(np.random.default_rng(seed).uniform(size=(50,12)).tolist())

    def step(self, action):
        a = np.asarray(action)
        if a.shape != (50,12) or a.dtype.kind not in "fiu" or not np.isfinite(a).all() or np.any((a<0)|(a>1)):
            raise ValueError("expected fifty legal twelve-dimensional vectors")
        values = self.problem.evaluate(a*self.problem.xu)/[2.,4.,6.]
        self.history.extend(dict(x=x,y=y) for x,y in zip(a.tolist(),values.tolist()))
        self.left-=len(a)

    def score(self):
        front_volume = 1.3**3-math.pi/6
        hv = HV(ref_point=np.full(3,1.3))(np.array([r["y"] for r in self.history]))
        return {"hypervolume":float(hv),"front_pct":float(hv/front_volume*100)}


def start(case):
    _, task, func, instance, seed = case
    if task=="wfg":
        return Wfg(func,seed)
    return Episode(task,instance if task=="bbob" else func,seed,func)


def visible(history):
    # Keep the same observation precision in the initial prompt and during search.
    def rounded(x):
        if isinstance(x,list):
            return [rounded(y) for y in x]
        return round(x,7)
    return [{"x":rounded(r["x"]),"y":rounded(r["y"])} for r in history]


def instructions(case, arm, targeted=None):
    lines=[BASE,TASKS[case[1]]]
    if arm=="hint":
        lines.append(EXTRA)
    elif arm=="targeted":
        lines.append(targeted[case[1]]["en"])
    elif arm!="direct":
        raise ValueError(f"Unknown prompt condition: {arm}")
    lines.append("Initial observations: "+json.dumps(visible(start(case).history),separators=(",",":")))
    return "\n".join(lines)


def score(case, code):
    episode=start(case)
    initial=list(episode.history)
    row={"case":case[0],"initial":initial,"initial_budget_left":episode.left,"actions":[]}
    try:
        with MiniRacer() as ctx:
            ctx.set_hard_memory_limit(128*1024**2)
            while episode.left:
                state=json.dumps({"history":visible(episode.history),"left":episode.left},separators=(",",":"))
                key=(case[-1]*65537+len(episode.history))%2**32
                js=f"(()=>{{let k={key};Math.random=()=>((k=(Math.imul(1664525,k)+1013904223)>>>0)/4294967296);{code}\nreturn JSON.stringify(policy({state}));}})()"
                action=json.loads(ctx.eval(js,timeout_sec=2))
                episode.step(action)
                row["actions"].append(action)
        row.update(episode.score())
        if row.get("feasible") is False:
            row["error"]="no eligible epoch-50 finalist"
    except Exception as exc:
        row["error"]=str(exc)[:350]
    row.update(history=episode.history, remaining=episode.left)
    if "error" not in row:
        if case[1]=="bbob":
            from cma import bbobbenchmarks
            f, optimum=bbobbenchmarks.instantiate(case[2],iinstance=case[3])
            assert np.isclose(f(initial[0]["x"]), initial[0]["y"],rtol=1e-8,atol=1e-8)
            row["optimum"]=float(optimum)
            row["gap_closed_pct"]=100*(min(r["y"] for r in initial)-row["best_objective"])/(min(r["y"] for r in initial)-optimum)
        elif case[1]=="lcbench":
            row["validation_accuracy"]=max(r["y"] for r in episode.history if r["x"][1]==50)
    return row


def collect(folder, model, prompt, keys, replay):
    policyfile=folder/"policy.json"
    if (folder/"generation-failure.json").is_file():
        if policyfile.exists():
            raise ValueError(f"Both solver and terminal generation failure in {folder}")
        return None
    if policyfile.exists():
        obj=json.loads(policyfile.read_text("utf8"))
        if obj["prompt"]!=prompt or obj["requested_model"]!=MODELS[model]:
            raise ValueError(f"Cached protocol differs in {folder}")
        return obj
    if replay:
        raise FileNotFoundError(policyfile)
    for attempt in range(1,3):
        try:
            obj=author(model,prompt,keys)
        except (RuntimeError, OSError, ValueError) as exc:
            dump(folder/f"attempt-{attempt}-failure.json",{"error":str(exc)[:400]})
            if attempt==2:
                raise
            time.sleep(2)
        else:
            dump(policyfile,obj)
            return obj


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys",type=Path)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--targeted",action="store_true",help="Run the benchmark-specific prompt arm on the same paired cases.")
    parser.add_argument("--controls",type=Path,default=OUT,help="Directory of the two saved control conditions for --targeted.")
    parser.add_argument("--replay",action="store_true")
    args=parser.parse_args()
    args.out=args.out or (TARGET_OUT if args.targeted else OUT)
    plan={"cases":CASES,"models":MODELS,"hint":EXTRA,"tasks":TASKS,"common":BASE,
          "generation_attempts_if_no_solver":2,"independent_generations_per_model_case_arm":1}
    catalog=None
    if args.targeted:
        catalog=json.loads((HERE/"benchmark_hints.json").read_text("utf8"))
        baseline_plan=(args.controls/"protocol.json").read_bytes()
        if json.loads(baseline_plan)!=json.loads(json.dumps(plan)):
            raise ValueError("Control cases, models or task protocol differ.")
        plan.update(targeted_catalog=catalog,arms=["targeted"],control_protocol_sha256=hashlib.sha256(baseline_plan).hexdigest())
    plan_path=args.out/"protocol.json"
    if plan_path.exists():
        if json.loads(plan_path.read_text("utf8"))!=json.loads(json.dumps(plan)):
            raise ValueError("Protocol changed. Pick a fresh --out.")
    else:
        if args.replay:
            raise FileNotFoundError(plan_path)
        dump(plan_path,plan)
    arms=("targeted",) if args.targeted else ("direct","hint")
    jobs=[(case,model,arm) for case in CASES for model in MODELS for arm in arms]
    random.Random(2811).shuffle(jobs)
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending={}
        for case,model,arm in jobs:
            folder=args.out/"runs"/case[0]/model/arm
            if args.targeted:
                for baseline in ("direct","hint"):
                    old=args.controls/"runs"/case[0]/model/baseline
                    if (old/"policy.json").exists():
                        saved=json.loads((old/"policy.json").read_text("utf8"))
                        if saved["prompt"]!=instructions(case,baseline) or saved["requested_model"]!=MODELS[model]:
                            raise ValueError(f"Control prompt or model changed: {old}")
                    elif not (old/"generation-failure.json").exists():
                        raise FileNotFoundError(old)
            future=pool.submit(collect,folder,model,instructions(case,arm,catalog),args.keys,args.replay)
            pending[future]=(case,model,arm,folder)
        for future in as_completed(pending):
            case,model,arm,folder=pending[future]
            try:
                obj=future.result()
            except Exception as exc:
                if args.replay or (folder/"policy.json").exists():
                    raise
                dump(folder/"generation-failure.json",{"error":str(exc)[:400]})
                obj=None
            if obj is None:
                print(case[0],model,arm,"NO SOLVER",flush=True)
                continue
            row=score(case,obj["code"])
            row["sha256"]=hashlib.sha256(obj["code"].encode()).hexdigest()
            dest=folder/"trajectory.json"
            if args.replay:
                assert row==json.loads(dest.read_text("utf8")),dest
            else:
                dump(dest,row)
            print(case[0],model,arm,row.get("error","OK"),flush=True)

if __name__=="__main__":
    main()
