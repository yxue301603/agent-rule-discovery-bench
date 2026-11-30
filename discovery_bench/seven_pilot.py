"""Generate independently sampled CLI policies and replay them on paired episodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import random
import time

from harness import MODELS, author

HERE = Path(__file__).resolve().parent
OUT = HERE / "seven_pilot"
COMMON = """Write a complete autonomous solver. Return one fenced JavaScript block defining function policy(s). It runs in plain JavaScript with no imports or tools, 2 seconds per call. Return one action. State is provided afresh each step: s.data (public instance fields), s.history (observations {x:action,y:result}), s.left (remaining budget). Math.random is seeded. Do not rely on saved variables or clocks. The same policy is evaluated on two unseen episodes independently."""
GENERIC = "Look for a repeatable pattern in the observations, test it, and use it to solve the task if it holds."
TASKS = {
    "compilergym": "Minimize the number of LLVM IR instructions. Each query restarts from the original program; return a nonempty array of up to 6 integer pass indices from s.data.passes (an ordered array of pass names). Applying a sequence costs its length out of 36 pass applications. Never spend more than s.left. Initial history contains {x:[],y:original_count}. The best observed count wins.",
    "gset": "Maximize a weighted undirected graph cut. s.data.n is vertex count and s.data.edges contains [zeroBasedU,zeroBasedV,weight]. Return an array of n values each either -1 or +1, defining the two sides. Score is the sum of weights of crossing edges. One starting cut is in history; propose 16 more cuts. Best observed cut wins.",
    "labs": "Minimize energy of a length s.data.n sequence of -1/+1. Energy is the sum over all positive lags k<n of the squared nonperiodic autocorrelation (sum_i x[i]*x[i+k]). Return one full +/-1 array. One starting sequence is in history; propose 16 more sequences. Best observed energy wins.",
    "macro": "Minimize wirelength of a placement of 32 macros. Return 64 finite coordinates in [-1,1], x of all 32 then y of all 32, paired by index. The evaluator repairs the placement and returns scalar wirelength. History includes 50 initial placements; propose 20 more layouts. Lowest observed wirelength wins.",
    "hwnas": "Maximize measured-feasible validation accuracy. s.data.catalog lists 256 objects {ops,acc}, with six integer edge types per cell (0 absent,1 skip,2 avgpool,3 conv1,4 conv3) and known validation accuracy in percent. Return an integer catalog index to measure. Observation y is the cell's measured device latency divided by the device limit; eligible iff y<=1. Eight random observations are given, then 12 queries. Repeats cost a query. Best accuracy among measured eligible cells wins.",
    "boptest": "Control a simulated building heat pump over 48 half-hour steps. Return a finite scalar heat pump command 0..1. s.data.current is {hour,indoor,outdoor,kw}, temperatures Celsius, electric power kW. Each history item records the previous command and its resulting observation of the same form. Minimize total electrical energy (kWh) plus four times comfort violation (degree-hours outside [20,23] Celsius). Each interval uses end-of-step measurements. No future weather is supplied.",
    "nethack": "Explore the dungeon to maximize in-game NetHack score before death or 250 actions. Return one string from s.data.actions (eight compass directions N,NE,E,SE,S,SW,W,NW, plus SEARCH,WAIT,DOWN,OPEN,KICK,MORE). s.data.map is the current visible 21x79 ASCII map as an array of row strings, s.data.current is {col,row,depth,hp,maxhp,score,turn,message}; s.history holds recent actions and their resulting records of the same form. The map uses standard NetHack ASCII. Actions OPEN and KICK may require a direction next. Game end or budget ends an episode.",
}
CASES = {"compilergym":["qsort","bitcount"],"gset":["G14","G39"],"labs":["N61","N77"],
         "macro":["bigblue1","bigblue2"],"hwnas":["pixel3","raspi4"],
         "boptest":["winter-day15","winter-day30"],"nethack":["seed161","seed277"]}
ARMS = ("direct","generic","targeted")


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":")),encoding="utf8")
    temp.replace(path)


def read(path):
    return json.loads(path.read_text("utf8"))


def design(out):
    hints=read(HERE/"benchmark_hints.json")
    prompts={task:{arm:"\n".join(filter(None,[COMMON,task_text,{"direct":"","generic":GENERIC,"targeted":hints[task]["en"]}[arm]]))
                   for arm in ARMS} for task,task_text in TASKS.items()}
    protocol=dict(cases=CASES,models=MODELS,prompts=prompts,policy_draws=1,max_generation_attempts=2,
                  js_step_seconds=2,primary="valid full episode, then task score; invalid vs invalid separate",generation_order_seed=11728)
    dest=out/"protocol.json"
    if dest.exists() and read(dest)!=protocol:
        raise ValueError("Protocol differs from saved file; use a fresh output path.")
    if not dest.exists():
        dump(dest,protocol)
    return prompts


def generate(folder, model, prompt, keys):
    if (folder/"policy.json").exists():
        old=read(folder/"policy.json")
        if old["prompt"]!=prompt or old["requested_model"]!=MODELS[model]:
            raise ValueError("Cached prompt or model mismatch")
        return "cached"
    for attempt in range(1,3):
        failed=folder/f"failure-{attempt}.json"
        if failed.exists():
            continue
        try:
            obj=author(model,prompt,keys)
        except (ValueError,OSError,RuntimeError) as exc:
            dump(failed,{"error":str(exc)[:400]})
            if attempt==1:
                time.sleep(2)
        else:
            dump(folder/"policy.json",obj)
            return "generated"
    return "generation failed"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["generate","evaluate","replay","audit"])
    p.add_argument("--tasks",nargs="+",choices=TASKS,default=list(TASKS))
    p.add_argument("--keys",type=Path)
    p.add_argument("--out",type=Path,default=OUT)
    p.add_argument("--workers",type=int,default=6)
    p.add_argument("--ready",action="store_true",help="Evaluate only policies already returned by the CLI workers.")
    args=p.parse_args()
    prompts=design(args.out)
    jobs=[(t,m,a) for t in args.tasks for m in MODELS for a in ARMS]
    if args.ready:
        if args.mode!="evaluate":
            p.error("--ready requires evaluate")
        jobs=[j for j in jobs if (args.out/"runs"/j[0]/j[1]/j[2]/"policy.json").is_file()]
    random.Random(11728).shuffle(jobs)
    def run(job):
        task,model,arm=job
        folder=args.out/"runs"/task/model/arm
        if args.mode=="generate":
            return generate(folder,model,prompts[task][arm],args.keys)
        from seven_environments import evaluate,audit_actions
        if not (folder/"policy.json").exists():
            if (folder/"failure-2.json").exists():
                return "no policy"
            raise FileNotFoundError(folder)
        obj=read(folder/"policy.json")
        if obj["prompt"]!=prompts[task][arm] or obj["requested_model"]!=MODELS[model]:
            raise ValueError("Cached prompt or model mismatch")
        statuses=[]
        for case in CASES[task]:
            dest=folder/(case+".json")
            if args.mode=="audit":
                old=read(dest)
                if old["code_sha256"]!=hashlib.sha256(obj["code"].encode()).hexdigest():
                    raise ValueError(f"Code hash differs: {dest}")
                audit_actions(task,case,old)
                statuses.append("audited")
                continue
            if args.mode=="evaluate" and dest.exists():
                old=read(dest)
                if old.get("code_sha256")!=hashlib.sha256(obj["code"].encode()).hexdigest():
                    raise ValueError(f"Score belongs to a different policy: {dest}")
                statuses.append(old["status"])
                continue
            result=evaluate(task,case,obj["code"])
            result["code_sha256"]=hashlib.sha256(obj["code"].encode()).hexdigest()
            if args.mode=="replay":
                if result!=read(dest):
                    raise ValueError(f"Replay mismatch: {dest}")
            else:
                dump(dest,result)
            statuses.append(result["status"])
        return "/".join(statuses)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures={pool.submit(run,j):j for j in jobs}
        for f in as_completed(futures):
            print(*futures[f],f.result(),flush=True)


if __name__=="__main__":
    main()
