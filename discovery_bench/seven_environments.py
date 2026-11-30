"""Small native episodes. All observation and reward computation stays with the evaluator."""
import csv
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
from py_mini_racer import MiniRacer

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
SEEDS={"G14":7401,"G39":7402,"N61":7403,"N77":7404,"bigblue1":7405,"bigblue2":7406,
       "pixel3":7407,"raspi4":7408,"qsort":7409,"bitcount":7410,
       "winter-day15":7411,"winter-day30":7412,"seed161":161,"seed277":277}


class BadAction(ValueError):
    pass


def sign_vector(action,n):
    if not isinstance(action,list) or len(action)!=n or any(type(x) not in (int,float) or x not in (-1,1) for x in action):
        raise BadAction(f"expected {n} signs, each -1 or 1")
    return np.asarray(action,dtype=np.int64)


def packed(obj):
    return json.dumps(obj,separators=(",",":"),allow_nan=False)


class Search:
    def __init__(self,task,case,graph_path=None):
        self.task=task
        self.history=[]
        self.data={}
        self.left=16
        rng=np.random.default_rng(SEEDS[case])
        if task=="gset":
            src=graph_path or ROOT/"selector-release/.cache/frontier/graphs"/case
            with src.open() as f:
                n,m=map(int,f.readline().split())
                edges=np.loadtxt(f,dtype=np.int64)
            assert edges.shape==(m,3)
            edges[:,:2]-=1
            self.u,self.v,self.w=edges.T
            self.data={"n":n,"edges":edges.tolist()}
            self.observe(rng.choice([-1,1],n).tolist())
        elif task=="labs":
            n=int(case[1:])
            self.data={"n":n}
            self.observe(rng.choice([-1,1],n).tolist())
        elif task=="macro":
            if str(ROOT/"bbob-api") not in sys.path:
                sys.path.insert(0,str(ROOT/"bbob-api"))
            import ext_agentic
            import chip_tasks
            if case=="bigblue1":
                engine=ext_agentic.evaluator()
                coords,wirelength=ext_agentic.frozen_initial()
                self.geometry=lambda a:engine.evaluate((np.array(a)+1)*112)
            else:
                circuit=chip_tasks.load(case)
                self.geometry=circuit.geometry
                coords,wirelength=circuit.frozen_initial()
            self.history=[dict(x=x,y=y) for x,y in zip(coords.tolist(),wirelength.tolist())]
            self.left=20
        elif task=="hwnas":
            ops,acc,latencies=hardware(case)
            ix=rng.choice(np.flatnonzero(np.isfinite(latencies)&(latencies>0)),256,replace=False)
            self.lat=latencies[ix]
            self.cap=float(np.percentile(self.lat,35))
            self.acc=acc[ix]
            self.data={"catalog":[{"ops":ops[i],"acc":float(acc[i])} for i in ix]}
            for i in rng.choice(256,8,replace=False):
                self.observe(int(i))
            self.left=12
        else:
            raise ValueError(task)
        self.diag=[]

    def observe(self,a):
        if self.task in ("gset","labs"):
            z=sign_vector(a,self.data["n"])
            if self.task=="gset":
                y=int(self.w[z[self.u]!=z[self.v]].sum())
            else:
                c=np.correlate(z,z,"full")[len(z):]
                y=int(c@c)
        elif self.task=="macro":
            if not isinstance(a,list) or len(a)!=64 or any(type(x) not in (float,int) or not -1<=x<=1 for x in a):
                raise BadAction("expected 64 finite bounded coordinates")
            result=self.geometry(a)
            y=float(result["hpwl"])
            self.diag.append({k:result[k] for k in ("repair_fallback","moved_macros")})
        elif self.task=="hwnas":
            if type(a)!=int or not 0<=a<len(self.lat):
                raise BadAction("expected integer architecture index")
            y=float(self.lat[a]/self.cap)
        self.history.append(dict(x=a,y=y))

    def step(self,a):
        self.observe(a)
        self.left-=1

    def state(self):
        return dict(data=self.data,history=self.history,left=self.left)

    def score(self):
        if self.task=="hwnas":
            eligible=[r["x"] for r in self.history if r["y"]<=1]
            return max((float(self.acc[i]) for i in eligible),default=None)
        values=[r["y"] for r in self.history]
        return max(values) if self.task=="gset" else min(values)

    def details(self):
        if self.task=="hwnas":
            return {"best_possible_accuracy":float(max(self.acc[self.lat<=self.cap])),"latency_cap":self.cap}
        if self.task=="macro":
            return {"repairs":self.diag}
        return {}

    def close(self):
        pass


@lru_cache(maxsize=2)
def hardware(device):
    directory=ROOT/"selector-release/.cache/tabular/nasbench201"
    with (directory/"graphfla.csv").open(encoding="utf8") as f:
        rows=sorted(csv.DictReader(f),key=lambda r:int(r["architecture_id"]))
    names=["none","skip_connect","avg_pool_3x3","nor_conv_1x1","nor_conv_3x3"]
    edges=["0_to_1","0_to_2","1_to_2","0_to_3","1_to_3","2_to_3"]
    assert len(rows)==15625 and all(int(r["architecture_id"])==i and r["eval_split"]=="x-valid" for i,r in enumerate(rows))
    ops=[[names.index(r["edge_"+e]) for e in edges] for r in rows]
    acc=np.array([np.mean([float(r[k]) for k in ("validation_accuracy_seed777","validation_accuracy_seed888","validation_accuracy_seed999") if r[k]]) for r in rows])
    with np.load(directory/"latencies.npz") as f:
        latency=f[device+"_latency"]
    return ops,acc,latency


def new_episode(task,case):
    if task in ("compilergym","boptest","nethack"):
        from seven_linux import make
        return make(task,case)
    return Search(task,case)


def audit_actions(task,case,record,episode_factory=new_episode):
    """Independently reapply each submitted action without executing the agent."""
    e=episode_factory(task,case)
    try:
        assert e.state()==record["initial"] and e.score()==record["initial_score"],case
        for i,step in enumerate(record["actions"]):
            assert e.left>0,(case,i)
            e.step(step["x"])
            assert e.history[-1]["y"]==step["y"],(case,i)
            if task=="nethack":
                assert e.data["map"]==step["map"],(case,i)
        assert e.score()==record["best_legal_score"] and e.left==record["remaining"],case
        assert e.details()==record["diagnostics"],case
        if record["status"]=="complete":
            assert e.left==0 and e.score()==record["score"],case
        elif record["status"]=="invalid_action":
            try:
                e.step(record["invalid_action"])
            except BadAction:
                pass
            else:
                raise AssertionError(f"Previously rejected action passed: {case}")
    finally:
        e.close()


def evaluate(task,case,code,episode_factory=new_episode,seed=None,view=None):
    e=episode_factory(task,case)
    try:
        initial=json.loads(packed(e.state()))
        row=dict(case=case,status="complete",initial=initial,initial_score=e.score(),actions=[])
        with MiniRacer() as js:
            js.set_hard_memory_limit(128*1024**2)
            while e.left:
                state=e.state()
                if view is not None:
                    state=view(state)
                step_seed=((SEEDS[case] if seed is None else seed)*65537+len(row["actions"]))%2**32
                script=f"(()=>{{let k={step_seed};Math.random=()=>((k=(Math.imul(1664525,k)+1013904223)>>>0)/4294967296);{code}\nreturn JSON.stringify(policy({packed(state)}));}})()"
                try:
                    action=json.loads(js.eval(script,timeout_sec=2))
                except Exception as exc:
                    row.update(status="policy_error",error=str(exc).splitlines()[0][:250])
                    break
                try:
                    e.step(action)
                except BadAction as exc:
                    row.update(status="invalid_action",error=str(exc),invalid_action=action)
                    break
                step=e.history[-1].copy()
                if task=="nethack":
                    step["map"]=list(e.data["map"])
                row["actions"].append(step)
        value=e.score()
        if row["status"]=="complete" and value is None:
            row.update(status="no_feasible_solution")
        row.update(remaining=e.left,best_legal_score=value,score=value if row["status"]=="complete" else None,diagnostics=e.details())
        return row
    finally:
        e.close()
