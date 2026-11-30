"""Paired local screening of additional suites, with held-out instances."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
from seven_pilot import ARMS, COMMON, GENERIC, HERE, MODELS, dump, generate, read
from seven_environments import BadAction, evaluate, audit_actions

ROOT=HERE.parent
OUT=HERE/"selection_20261129"
CACHE=ROOT/"selector-release/.cache"
CEC=ROOT/"benchmark_review/bench_search_20261107/cec_pilot/v2"
sys.path.append(str(ROOT/"selector-release"))

SPEC={
 "taillard":(["ta031","ta071"],"Minimize permutation flowshop makespan. s.data.times[machine][job] is processing time. All jobs follow the same machine order, each machine processes jobs in the submitted order, without overlap. Return a full permutation of zero-based job IDs. One random initial order, 12 further submissions. y is makespan.",
             "Consider how the relative order of jobs changes idle time at bottleneck machines. Decide whether and how to exploit any repeatable relation."),
 "pmedian":(["pmed8","pmed18"],"Minimize sum of distances from every node to its nearest open center. s.data.dist[i][j] is distance, s.data.p is the required number of centers. Return exactly p distinct zero-based indices. One random initial set, 12 further submissions. y is total distance.",
             "Consider whether overlapping service areas explain which facility replacements help. Decide whether and how to use that relationship."),
 "ioh":(["epi32","epi40"],"Maximize an unknown score on binary strings of s.data.n bits. Submit a full array of zeros and ones. One scored starting string and 72 further queries. y is the scalar score.",
         "Consider whether the effect of flipping one bit depends on other bits. Decide how to test and use any interactions you find."),
 "cec":(["C04","C20"],"Minimize an unknown objective subject to two unknown inequalities. Return a length-30 vector with coordinates in [-s.data.bound,s.data.bound]. y={f,g}, where feasible means both g values <=0. Best feasible f wins. One random initial point and 60 extra queries.",
         "Consider locally modelling the active constraint boundaries from observed signed residuals. Decide whether and how to use the model to find better feasible points."),
 "acrobot":(["s317","s823"],"Swing up a two-link pendulum by applying torque to its elbow. Choose integer 0, 1 or 2 for negative, zero or positive torque. The latest observation is s.data.current=[cos(q1),sin(q1),cos(q2),sin(q2),dq1,dq2]; q1 is relative to downward vertical and q2 relative to the first link. Each action yields the next observation. Reach tip height -cos(q1)-cos(q1+q2)>1 as quickly as possible. Native reward is -1 on each nonterminal step, 0 on success; 500 steps maximum.",
            "Consider whether the swing phase changes which torque adds useful energy. Decide how to test that relationship from the motion you observe and whether to use it."),
 "movielens":(["profileA","profileB"],"Recommend ten films to one anonymous user. s.data.items is an array of 70 movies with genres (binary vector), mean (mean rating by other users), and count (number of such ratings). Indices 0..39 are for eliciting ratings; 40..69 are a disjoint fixed recommendation panel. Four ratings (1 to 5 stars) start in history. With s.left>1 return a previously unrated integer index 0..39 and receive its rating. With s.left===1 return a ranked array of ten distinct indices from 40..69. You get eight queries and one final list. Maximize NDCG@10 using gain 2^rating-1 on the recommendation panel.",
             "Consider whether this user's ratings depart from other users' averages in a repeatable way for some genres or combinations. Decide which observations could test that idea and how to use what you learn for the final ranking.")
}
SEED={name:91129+i for i,name in enumerate(c for cases,_,_ in SPEC.values() for c in cases)}
def prompt(task,arm):
    _,desc,hint=SPEC[task]
    return "\n".join(filter(None,[COMMON,desc,{"targeted":hint,"generic":GENERIC,"direct":""}[arm]]))

@lru_cache(None)
def suite(task):
    from selection_bench import flowshop, pmedian
    return {c.name:c for c in {"taillard":flowshop,"pmedian":pmedian}[task].load_cases(CACHE)}

class Screen:
    def __init__(self,task,case):
        self.task,self.case=task,case
        rng=np.random.default_rng(SEED[case])
        self.history=[]
        self.left=12
        self.reference=None
        if task in ("pmedian","taillard"):
            self.problem=suite(task)[case]
            self.reference=self.problem.reference
            self.data=({"times":self.problem.processing.tolist()} if task=="taillard" else
                       {"p":self.problem.p,"dist":self.problem.distances.tolist()})
            x=list(map(int,self.problem.initial(rng)))
        elif task=="ioh":
            import ioh
            n=int(case[3:])
            self.problem=ioh.get_problem(7,instance=11 if n==32 else 15,dimension=n,problem_class=ioh.ProblemClass.PBO)
            self.data={"n":n}
            self.reference=float(self.problem.optimum.y)
            self.left=72
            x=rng.integers(2,size=n).tolist()
        else:
            self.data={"bound":10 if case=="C04" else 100}
            self.left=60
            x=rng.uniform(-self.data["bound"],self.data["bound"],30).tolist()
        self.left+=1
        self.step(x)

    def step(self,x):
        if self.task in ("pmedian","taillard"):
            try:
                y=float(self.problem.evaluate(x))
            except (TypeError,ValueError,IndexError) as e:
                raise BadAction(str(e)) from e
        elif self.task=="ioh":
            if not isinstance(x,list) or len(x)!=self.data["n"] or any(type(v)!=int or v not in (0,1) for v in x):
                raise BadAction("invalid binary string")
            y=float(self.problem(x))
        else:
            if not isinstance(x,list) or len(x)!=30 or any(type(v) not in (float,int) or not abs(v)<=self.data["bound"] for v in x):
                raise BadAction("invalid real vector")
            fn=int(self.case[1:])
            line=" ".join(map(str,[fn,*x]))+"\n"
            proc=subprocess.run([str(CEC/"build/RDE26/checker.exe")],input=line,text=True,capture_output=True,
                                cwd=CEC/"runs/RDE26"/(self.case+"_seed11"),timeout=10,check=True)
            vals=list(map(float,proc.stdout.split()))
            y={"f":vals[0],"g":vals[1:3]}
        self.history.append(dict(x=x,y=y))
        self.left-=1

    def score(self):
        if self.task=="cec":
            return min((r["y"]["f"] for r in self.history if max(r["y"]["g"])<=0),default=None)
        return (max if self.task=="ioh" else min)(r["y"] for r in self.history)
    def details(self):
        if self.task=="cec":
            return {"feasible_count":sum(max(r["y"]["g"])<=0 for r in self.history)}
        return {"reference":self.reference}
    def state(self):
        return dict(data=self.data,left=self.left,history=self.history)
    def close(self):
        pass


class Acrobot:
    def __init__(self, case):
        import gymnasium
        self.env = gymnasium.make("Acrobot-v1")
        state, _ = self.env.reset(seed=int(case[1:]))
        self.current = state.tolist()
        self.left = 500
        self.total = 0.
        self.history = []
        self.success = False

    def state(self):
        return dict(data={"current": self.current}, left=self.left, history=self.history)

    def step(self, action):
        if type(action) is not int or action not in (0, 1, 2):
            raise BadAction("expected an integer torque index in 0..2")
        state, reward, terminal, truncated, _ = self.env.step(action)
        self.current = state.tolist()
        self.history.append(dict(x=action, y=self.current))
        self.total += float(reward)
        self.success = bool(terminal)
        self.left = 0 if terminal or truncated else self.left - 1

    def score(self):
        return self.total

    def details(self):
        return dict(success=self.success, steps=len(self.history))

    def close(self):
        self.env.close()


def environment(task, case):
    if task == "movielens":
        from selection_movielens import MovieLens
        return MovieLens(case)
    return Acrobot(case) if task == "acrobot" else Screen(task, case)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["generate","evaluate","audit"])
    p.add_argument("--keys",type=Path)
    p.add_argument("--model",choices=sorted(MODELS),default="codex")
    p.add_argument("--out",type=Path,default=OUT,help="Use a new directory for a fresh policy draw.")
    p.add_argument("--tasks",nargs="+",choices=sorted(SPEC),default=list(SPEC))
    p.add_argument("--arms",nargs="+",choices=ARMS,default=ARMS)
    args=p.parse_args()
    jobs=[(t,a) for t in args.tasks for a in args.arms]
    random.Random(91129).shuffle(jobs)
    def run(job):
        t,a=job
        d=args.out/"runs"/t/a
        question=prompt(t,a)
        if args.mode=="generate":
            return t,a,generate(d,args.model,question,args.keys)
        if not (d/"policy.json").exists() and (d/"failure-2.json").exists():
            return t,a,"no policy"
        obj=read(d/"policy.json")
        assert obj["prompt"]==question and obj["requested_model"]==MODELS[args.model]
        results=[]
        for case in SPEC[t][0]:
            dest=d/(case+".json")
            if args.mode=="evaluate" and not dest.exists():
                r=evaluate(t,case,obj["code"],episode_factory=environment,seed=SEED[case])
                dump(dest,r)
            r=read(dest)
            audit_actions(t,case,r,episode_factory=environment)
            results.append((case,r["status"],r["score"]))
        return t,a,results
    with ThreadPoolExecutor(max_workers=5 if args.mode=="generate" else 1) as pool:
        for result in pool.map(run,jobs):
            print(result,flush=True)
