"""Official scorers for five additional suites and preregistered policy-view interventions."""
import numpy as np

from formal_five import SEEDS
from seven_environments import BadAction, Search, audit_actions, evaluate


class WfgBatch:
    def __init__(self,case):
        from paired_comparison import Wfg
        self.problem=Wfg(int(case[3:]),SEEDS[case])
        self.history=[]

    @property
    def left(self):
        return self.problem.left

    def state(self):
        return dict(data={},history=self.problem.history,left=self.left)

    def step(self,batch):
        try:
            self.problem.step(batch)
        except (ValueError,TypeError,OverflowError) as exc:
            raise BadAction(str(exc)) from exc
        self.history.append(dict(x=batch,y=[r["y"] for r in self.problem.history[-50:]]))

    def score(self):
        return self.problem.score()["hypervolume"]

    def details(self):
        from formal_five import REPLICATION
        return {"hypervolume":self.score()} if REPLICATION else self.problem.score()

    def close(self):
        pass


def environment(task,case):
    if task=="compilergym":
        from seven_linux import Compiler
        return Compiler(case)
    if task=="wfg":
        return WfgBatch(case)
    if task=="movielens":
        from selection_movielens import MovieLens
        return MovieLens(case)
    if task=="ioh":
        import ioh
        from selection_screen import Screen
        dimension,instance=map(int,case[1:].split("-i"))
        e=Screen.__new__(Screen)
        e.task,e.case,e.history,e.left="ioh",case,[],73
        e.problem=ioh.get_problem(7,instance=instance,dimension=dimension,problem_class=ioh.ProblemClass.PBO)
        e.reference=float(e.problem.optimum.y)
        e.data={"n":dimension}
        e.step(np.random.default_rng(SEEDS[case]).integers(2,size=dimension).tolist())
        return e
    if task=="gset":
        import seven_environments
        seven_environments.SEEDS[case]=SEEDS[case]
        if case.endswith("-induced90"):
            from formal_five import OUT
            return Search(task,case,graph_path=OUT/"graphs"/case)
        return Search(task,case)
    raise ValueError(task)


def masked_view(task,case,s):
    h=s["history"]
    rng=np.random.default_rng(SEEDS[case]*65537+len(h))
    if task=="movielens":
        if s["left"]>1:
            return s
        hh=[dict(x=r["x"],y=int(np.floor(s["data"]["items"][r["x"]]["mean"]+.5))) for r in h]
    elif task=="compilergym":
        hh=[dict(x=sorted(r["x"]),y=r["y"]) for r in h]
    elif task=="ioh":
        x=2*np.array([r["x"] for r in h])-1
        y=np.array([r["y"] for r in h])
        centered=x-x.mean(axis=0)
        beta=np.linalg.solve(centered.T@centered+np.eye(x.shape[1]),centered.T@(y-y.mean()))
        hh=[dict(x=r["x"],y=float(v)) for r,v in zip(h,y.mean()+centered@beta)]
    elif task=="gset":
        values=np.array([r["y"] for r in h])
        others=np.flatnonzero(np.arange(len(h))!=np.argmax(values))
        values[others]=values[rng.permutation(others)]
        hh=[dict(x=r["x"],y=int(v)) for r,v in zip(h,values)]
    else:
        values=np.array([r["y"] for r in h])
        norms=np.linalg.norm(values,axis=1,keepdims=True)
        directions=values/np.maximum(norms,1e-30)
        hh=[dict(x=r["x"],y=v.tolist()) for r,v in zip(h,norms*directions[rng.permutation(len(h))])]
    return dict(s,history=hh)


def score(task,case,code,masked):
    view=(lambda s:masked_view(task,case,s)) if masked else None
    return evaluate(task,case,code,episode_factory=environment,seed=SEEDS[case],view=view)


def audit(task,case,result):
    audit_actions(task,case,result,episode_factory=environment)
