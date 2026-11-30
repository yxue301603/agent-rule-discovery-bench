"""Bounded, paired policy-synthesis pilot. The scorer owns every objective evaluation."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from py_mini_racer import MiniRacer

from harness import MODELS, author

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "selector-release/.cache/tabular/lcbench"
SPLITS = {"bbob": [1, 31, 32, 33], "lcbench": [0, 6, 16, 26]}
COMMON = """Write a complete adaptive solver in plain JavaScript for the local mathematical runtime.
Return one fenced javascript block with function policy(s). No file access, tools or external packages.
You choose queries freely and may implement any computation. Each invocation receives all observations;
do not use global mutable state. Math.random() is reproducibly seeded per call. Do not use a clock.
s.history is an array of {x,y}. For s.mode='act', return the next query x. For s.mode='probe',
return one finite predicted score for each x in s.probes, aligned in order. Only ranking is graded.
Probes are scored after search and never give feedback. Your code runs on new hidden instances too.
Keep code compact. A short comment may describe your strategy."""
TASK = {
    "bbob": "Minimize an unknown continuous scalar function on [-5,5]^3. x is a length-3 array. "
            "Start from 6 scored points, with 18 further single queries. s.left is queries remaining.",
    "lcbench": "Allocate training to 12 anonymous configurations to maximize final epoch-50 validation accuracy. "
               "x=[id,epoch], id=0..11. Initial prefix epochs 1..4 for every id. Budget 110 further "
               "epochs. Advancing an id from e to t costs t-e; every intermediate epoch becomes visible. "
               "Use integers, strictly advance and respect s.left. Only measured epoch-50 finalists qualify. "
               "The scorer chooses the finalist with highest validation accuracy; test accuracy stays hidden. "
               "Probes predict epoch-50 scores of configurations that have not finished.",
}
HINT = """Look for a repeatable relationship in the observations. Design your own check and exploit
the relationship if it predicts well. In a comment state what would falsify it. s.useRule=true in
normal runs. When false, disable just your rule-based decision and use your own fallback, retaining
the same budget and initialization. Both branches must be complete solvers."""

def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    staging.replace(path)


def save_or_verify(path, row, replay):
    if replay:
        saved = json.loads(path.read_text("utf8"))
        if any(key not in row or row[key] != value for key, value in saved.items()):
            raise ValueError(f"Replay differs from the saved trajectory: {path}")
    else:
        dump(path, row)


class Episode:
    def __init__(self, task, instance, seed, function=8):
        self.task = task
        self.rng = np.random.default_rng(seed)
        self.history = []
        self.trace = []
        if task == "bbob":
            import cocoex
            self.suite = cocoex.Suite("bbob", f"instances: {instance}", f"dimensions: 3 function_indices: {function}")
            self.problem = self.suite[0]
            self.left = 24
            for x in self.rng.uniform(-5, 5, (6, 3)):
                self.step(x.tolist())
        else:
            table = np.load(DATA / "objectives_evaluations.npy", mmap_mode="r")
            ids = self.rng.choice(table.shape[1], 12, replace=False)
            self.curves = table[instance, ids, 0]
            self.epochs = [0] * 12
            self.left = 158
            for i in range(12):
                self.step([i, 4])
        self.trace.clear()

    def step(self, x):
        if self.task == "bbob":
            if not isinstance(x, list) or len(x) != 3 or not all(type(v) in (int, float) and math.isfinite(v) and abs(v) <= 5 for v in x):
                raise ValueError("query must have three finite coordinates in [-5,5]")
            self.history.append({"x": x, "y": float(self.problem(x))})
            self.left -= 1
        else:
            if not isinstance(x, list) or len(x) != 2 or any(type(v) is not int for v in x):
                raise ValueError("query must be integer [id,epoch]")
            i, t = x
            if not 0 <= i < 12 or not self.epochs[i] < t <= 50 or t - self.epochs[i] > self.left:
                raise ValueError("invalid advance or budget exceeded")
            for e in range(self.epochs[i] + 1, t + 1):
                self.history.append({"x": [i, e], "y": float(self.curves[i, e-1, 0])})
            self.left -= t - self.epochs[i]
            self.epochs[i] = t
        self.trace.append({"x": x, "remaining": self.left})

    def probes(self):
        if self.task == "bbob":
            points = self.rng.uniform(-5, 5, (12, 3)).tolist()
            return points, [float(self.problem(x)) for x in points]
        ids = [i for i, e in enumerate(self.epochs) if e < 50]
        return [[i, 50] for i in ids], [float(self.curves[i, 49, 0]) for i in ids]

    def score(self):
        if self.task == "bbob":
            return {"best_objective": min(r["y"] for r in self.history), "final_target_hit": bool(self.problem.final_target_hit)}
        finished = [i for i, e in enumerate(self.epochs) if e == 50]
        if not finished:
            return {"feasible": False, "regret_pp": None}
        winner = max(finished, key=lambda i: self.curves[i, 49, 0])
        return {"feasible": True, "regret_pp": float(max(self.curves[:, 49, 0]) - self.curves[winner, 49, 0]),
                "test_accuracy": float(self.curves[winner, 49, 3])}


REFERENCE = {
    "bbob": """function policy(s){const h=s.history,b=h.reduce((a,b)=>a.y<b.y?a:b);
    if(s.mode==='probe')return s.probes.map(x=>h.reduce((p,r)=>dist(x,r.x)<dist(x,p.x)?r:p).y);
    function dist(a,b){return a.reduce((v,x,i)=>v+(x-b[i])**2,0)}
    let k=18-s.left;return b.x.map((v,i)=>Math.max(-5,Math.min(5,v+(i===Math.floor(k/2)%3?(k%2?1:-1)*2**(1-Math.floor(k/6)):0))))}""",
    "lcbench": """function policy(s){let rows={};for(const r of s.history)rows[r.x[0]]=r;
    if(s.mode==='probe')return s.probes.map(x=>rows[x[0]].y);
    let r=Object.values(rows).filter(r=>r.x[1]<50).sort((a,b)=>b.y-a.y)[0];
    return [r.x[0],Math.min(50,r.x[1]+s.left)]}""",
}
RANDOM = {
    "bbob": "function policy(s){if(s.mode==='probe')return s.probes.map(()=>0); return Array.from({length:3},()=>10*Math.random()-5)}",
    "lcbench": """function policy(s){if(s.mode==='probe')return s.probes.map(()=>0);let e=Array(12).fill(0);
    for(let r of s.history)e[r.x[0]]=r.x[1];let ids=e.map((v,i)=>i).filter(i=>e[i]<50);
    let i=ids[Math.floor(Math.random()*ids.length)];return [i,Math.min(50,e[i]+s.left)]}""",
}

def evaluate(task, instance, seed, code, use_rule=True, revise=None, function=8):
    episode = Episode(task, instance, seed, function)
    midpoint = episode.left // 2
    initial = list(episode.history)
    result = {"task": task, "instance": instance, "seed": seed, "use_rule": use_rule, "initial": initial}
    def invoke(ctx, mode, probes):
        state = dict(mode=mode, history=episode.history, left=episode.left, probes=probes, useRule=use_rule)
        key = (seed * 65537 + len(episode.history)) % 2**32
        # Fresh context state for the policy is implicit in the function expression.
        expr = f"(()=>{{let k={key};Math.random=()=>((k=(Math.imul(1664525,k)+1013904223)>>>0)/4294967296);{code}\nreturn JSON.stringify(policy({json.dumps(state)}));}})()"
        return json.loads(ctx.eval(expr, timeout_sec=1.0))
    try:
        with MiniRacer() as ctx:
            ctx.set_hard_memory_limit(64 * 1024**2)
            while episode.left:
                episode.step(invoke(ctx, "act", []))
                if revise is not None and 0 < episode.left <= midpoint:
                    code = revise(code, episode.history, episode.left)
                    revise = None
            result.update(episode.score())
            points, labels = episode.probes()
            predictions = invoke(ctx, "probe", points)
            if not isinstance(predictions, list) or len(predictions) != len(points) or not all(type(p) in (int,float) and math.isfinite(p) for p in predictions):
                raise ValueError("invalid probe scores")
            pairs = [(np.sign(labels[i]-labels[j]), np.sign(predictions[i]-predictions[j]))
                     for i in range(len(points)) for j in range(i) if labels[i] != labels[j]]
            result.update(probes=points, predictions=predictions, labels=labels, pairs=len(pairs),
                          concordance=float(np.mean([1 if a==b else .5 if b==0 else 0 for a,b in pairs])) if pairs else None)
    except Exception as exc:
        result["error"] = str(exc)[:350]
    result.update(history=episode.history, trace=episode.trace, remaining=episode.left)
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--task", choices=TASK, required=True)
    p.add_argument("--agent", choices=["reference","random",*MODELS], required=True)
    p.add_argument("--arm", choices=["direct","discovery"], default="direct")
    p.add_argument("--out", type=Path, default=HERE/"runs")
    p.add_argument("--replay", action="store_true")
    p.add_argument("--keys", type=Path, help="two-line file with gateway URL and API key")
    a = p.parse_args()
    run = a.out / a.task / a.agent / a.arm
    path = run / "policy.json"
    if path.exists():
        policy = json.loads(path.read_text("utf8"))
    else:
        if a.replay:
            p.error("no saved policy to replay")
        if a.agent in ("reference","random"):
            code = (REFERENCE if a.agent=="reference" else RANDOM)[a.task]
            policy = {"code":code,"agent":a.agent}
        else:
            dev = Episode(a.task, SPLITS[a.task][0], 71)
            prompt = "\n".join([COMMON, TASK[a.task], HINT if a.arm=="discovery" else "",
                              "One development instance's initial observations:",json.dumps(dev.history)])
            policy = author(a.agent, prompt, a.keys)
        dump(path, policy)
    digest = hashlib.sha256(policy["code"].encode()).hexdigest()
    errors = 0
    for j, instance in enumerate(SPLITS[a.task]):
        for flag in ([True,False] if a.arm=="discovery" else [True]):
            row = evaluate(a.task, instance, 71+j, policy["code"], flag)
            row.update(split="development" if j==0 else "holdout", policy_sha256=digest)
            save_or_verify(run / f"{row['split']}-{instance}-{'on' if flag else 'off'}.json", row, a.replay)
            errors += int("error" in row)
            print(instance,flag,{k:row[k] for k in ("best_objective","regret_pp","concordance","error") if k in row},flush=True)
    if errors:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
