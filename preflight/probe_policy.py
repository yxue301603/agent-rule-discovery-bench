"""Frozen reference-transport fixtures, for execution inside a network-free container only."""
import json
import os
import random
import sys
from pathlib import Path

def send(obj):
    print(json.dumps(obj,allow_nan=False,separators=(",",":")),flush=True)

def read():
    return json.loads(input())

def macro(spec):
    # Corresponds to frozen RandomSearchAlgorithm.ask with the 50 supplied
    # configurations already replayed. Host independently checks every proposal.
    assert len(spec["prefix"])==50
    rng=random.Random(spec["seed"])
    for _ in range(spec["budget"]):
        send({"ask":{p["name"]:rng.uniform(p["low"],p["high"]) for p in spec["parameters"]}})
        observed=read()
        assert set(observed)=={"hpwl","elapsed_seconds"}
    send({"done":True})

def bbob(spec):
    sys.path.insert(0,"/deps")
    from scipy.optimize import fmin
    def objective(point):
        send({"ask":point.tolist()})
        response=read()
        if response.get("stop"):
            raise StopIteration
        return response["y"]
    try:
        x=fmin(objective,spec["start"],disp=False)
        objective(x)
    except StopIteration:
        pass
    send({"done":True})

def main():
    flag=Path("/tmp/transient")
    assert not flag.exists()
    flag.write_text("self-check")
    assert not any(key in os.environ for key in ("ANTHROPIC_API_KEY","OPENAI_API_KEY","DISCOVERY_API_KEY",
        "DEEPSEEK_API_KEY","DSH_HOME","CODEX_HOME","PREPARE_HOST_CANARY"))
    assert not any(Path(path).exists() for path in ("/var/run/docker.sock","/source","/bench-cache","/ref","/out"))
    # On Docker Desktop, several dormant kernel tunnel devices are visible
    # even with --network none. Inspect UP flags and routes instead of names.
    interfaces=Path("/sys/class/net")
    assert {p.parent.name for p in interfaces.glob("*/flags") if int(p.read_text(),16)&1}=={"lo"}
    assert not Path("/proc/net/route").read_text().splitlines()[1:]
    assert all(line.split()[-1]=="lo" for line in Path("/proc/net/if_inet6").read_text().splitlines())
    send({"clean":True})
    spec=read()
    {"macro":macro,"bbob":bbob}[spec["kind"]](spec)

if __name__=="__main__":main()
