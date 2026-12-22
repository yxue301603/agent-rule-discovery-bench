"""Container-only adapter for the two fixed, reviewed reference programs."""
import json
import math
import os
from pathlib import Path
import runpy
import sys


def response(record):
    sys.__stdout__.write(json.dumps(record,allow_nan=False,separators=(",",":"))+"\n")
    sys.__stdout__.flush()


def read():
    return json.loads(sys.stdin.buffer.readline())


class NoBudget(Exception):
    pass


class Objective:
    def __init__(self,spec):
        for k in ("dimension","number_of_objectives","number_of_constraints",
                  "initial_solution","lower_bounds","upper_bounds"):
            setattr(self,k,spec[k])
        self.final_target_hit=False
        self.evaluations=0

    def __call__(self,x):
        point=list(x)
        if len(point)!=self.dimension or any(isinstance(v,bool) or not math.isfinite(v) for v in point):
            raise ValueError("Invalid input for the original dimension")
        response({"ask":list(map(float,point))})
        r=read()
        if r.get("stop"):
            raise NoBudget
        if set(r)!={"y","evaluations","final_target_hit"} or r["evaluations"]!=self.evaluations+1:
            raise ValueError("Unexpected objective observation")
        self.evaluations=r["evaluations"]
        self.final_target_hit=r["final_target_hit"]
        return r["y"]


def bbob(program,spec):
    objective=Objective(spec)
    try:
        returned=program["fmin"](objective,spec["start"])
        if objective.evaluations<spec["budget"]:
            objective(returned)
    except NoBudget:
        assert objective.evaluations==spec["budget"]
    assert 0<objective.evaluations<=spec["budget"]


def macro(program,spec):
    fields=("visible_task_id","short_task","task_facts","objective","parameters","budget")
    strategy=program["Strategy"]()
    strategy.setup({k:spec[k] for k in fields},spec["seed"])
    assert len(spec["prefix"])==50
    strategy.replay(spec["prefix"])
    for _ in range(spec["budget"]):
        x=strategy.ask()
        response({"ask":x})
        obs=read()
        assert set(obs)=={"hpwl","elapsed_seconds"}
        strategy.tell(x,obs["hpwl"],obs["elapsed_seconds"])


if __name__=="__main__":
    sys.stdout=sys.stderr
    assert not any(key in os.environ for key in ("ANTHROPIC_API_KEY","OPENAI_API_KEY","DEEPSEEK_API_KEY",
                                                "DSH_API_KEY","CODEX_HOME","PREPARE_HOST_CANARY"))
    assert not any(Path(k).exists() for k in ("/source","/ref","/bench-cache","/out","/var/run/docker.sock"))
    assert {p.parent.name for p in Path("/sys/class/net").glob("*/flags") if int(p.read_text(),16)&1}=={"lo"}
    assert not Path("/proc/net/route").read_text().splitlines()[1:]
    assert not Path("/tmp/submission-seen").exists()
    Path("/tmp/submission-seen").touch()
    sys.path.insert(0,"/deps")
    response({"clean":True})
    payload=read()
    module=runpy.run_path("/submission.py")
    {"macro":macro,"bbob":bbob}[payload["kind"]](module,payload)
    response({"done":True})
