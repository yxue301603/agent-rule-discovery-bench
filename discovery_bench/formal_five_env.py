"""Local scorers; all observation interventions apply solely to the policy's view."""
import json
import subprocess
import sys

import numpy as np

from formal_five import HERE, SEEDS
from seven_environments import BadAction, Search, audit_actions, evaluate


class Optimization:
    def __init__(self,task,case):
        from pilot import DATA, Episode
        self.task=task
        if task=="bbob":
            function,instance=case[1:].split("-i")
            self.env=Episode(task,int(instance),SEEDS[case],int(function))
        else:
            names=json.loads((DATA/"metadata.json").read_text())["task_names"]
            self.env=Episode(task,names.index(case),SEEDS[case])
        self.history=self.env.history

    @property
    def left(self):
        return self.env.left

    def state(self):
        return dict(data={},history=self.history,left=self.left)

    def step(self,x):
        try:
            self.env.step(x)
        except ValueError as exc:
            raise BadAction(str(exc)) from exc

    def score(self):
        if self.task=="bbob":
            return min(r["y"] for r in self.history)
        return max((r["y"] for r in self.history if r["x"][1]==50),default=None)

    def details(self):
        return self.env.score()

    def close(self):
        if self.task=="bbob":
            self.env.problem.free()
            self.env.suite.free()


class Constrained:
    def __init__(self,case):
        base=HERE.parent/"benchmark_review/bench_search_20261107/cec_pilot/v2"
        self.fn=int(case[1:])
        self.bound=10 if case=="C05" else 100
        self.history=[]
        self.left=61
        self.proc=subprocess.Popen([str(HERE.parent/"tmp/formal_cec_checker.exe")],
                                   cwd=base/"runs/RDE26/C20_seed11",stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE,text=True,bufsize=1)
        self.step(np.random.default_rng(SEEDS[case]).uniform(-self.bound,self.bound,30).tolist())

    def step(self,x):
        if not isinstance(x,list) or len(x)!=30 or any(type(v) not in (float,int) or not abs(v)<=self.bound for v in x):
            raise BadAction("expected a legal 30-dimensional point")
        self.proc.stdin.write(" ".join(map(str,[self.fn,*x]))+"\n")
        self.proc.stdin.flush()
        f,g1,g2=map(float,self.proc.stdout.readline().split())
        self.history.append(dict(x=x,y=dict(f=f,g=[g1,g2])))
        self.left-=1

    def state(self):
        return dict(data={"bound":self.bound},history=self.history,left=self.left)

    def score(self):
        return min((r["y"]["f"] for r in self.history if max(r["y"]["g"])<=0),default=None)

    def details(self):
        return {"feasible_count":sum(max(r["y"]["g"])<=0 for r in self.history)}

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()


def environment(task,case):
    if task=="boptest":
        from seven_linux import Thermal
        return Thermal(case)
    if task=="macro":
        package=str(HERE.parent/"bbob-api")
        if package not in sys.path:
            sys.path.append(package)
        import chip_tasks
        from formal_five import REPLICATION
        if REPLICATION:
            chip_tasks.SOURCE_HASHES.update(json.loads((HERE/"replication_20261130/circuit_hashes.json").read_text()))
        chip_tasks.SOURCE_HASHES.update({
            "adaptec1":"40e5e7579de9dd9f416901f8475d52f1a1ee940295295bf23a9c8bdd452588f6",
            "bigblue4":"b345e2819bc3c9db8cc1fe3aa9bfbbd161a8003cd9db2877310d4acbfbbb1fea",
            "superblue1":"d3397ec8be00f8b7fd1b99bf1c7a5ccb5bbf86782b03102106e6488c61571ed1"})
        c=chip_tasks.load(case)
        e=Search.__new__(Search)
        coords,values=c.frozen_initial()
        e.task,e.data,e.geometry,e.left,e.diag=task,{},c.geometry,20,[]
        e.history=[dict(x=x,y=y) for x,y in zip(coords.tolist(),values.tolist())]
        return e
    if task=="cec":
        return Constrained(case)
    return Optimization(task,case)


def intervention(task,code,seed):
    shuffle=f"""let q=({seed}+h.length*7919)>>>0;
    function scramble(a){{for(let i=a.length-1;i>0;i--){{q=(Math.imul(q,1664525)+1013904223)>>>0;
    const j=Math.floor(q/4294967296*(i+1)); [a[i],a[j]]=[a[j],a[i]];}} return a;}}"""
    if task in ("bbob","macro"):
        transform=shuffle+"""
        let best=0; for(let i=1;i<h.length;i++) if(h[i].y<h[best].y) best=i;
        const ys=scramble(h.filter((_,i)=>i!==best).map(r=>r.y));
        for(let i=0,j=0;i<h.length;i++) if(i!==best) h[i].y=ys[j++];"""
    elif task=="boptest":
        transform=shuffle+"const commands=scramble(h.map(r=>r.x)); h.forEach((r,i)=>r.x=commands[i]);"
    elif task=="cec":
        transform="for(const r of h) r.y.g=r.y.g.map(Math.sign);"
    else:
        transform="const last={}; for(const r of h) last[r.x[0]]=r.y; for(const r of h) r.y=last[r.x[0]];"
    return "function policy(s){const h=s.history;"+transform+"\nreturn (function(state){"+code+"\nreturn policy(state);})(s);}"


def score(task,case,code,masked):
    if masked:
        code=intervention(task,code,SEEDS[case])
    return evaluate(task,case,code,episode_factory=environment,seed=SEEDS[case])


def audit(task,case,result):
    audit_actions(task,case,result,episode_factory=environment)
