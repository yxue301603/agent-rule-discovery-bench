"""Replay fixed controller wiring against all 300 held-in Dev episodes only."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from protocols.alchemy import assets
from transfer_review.checks.common import REPO, publish, require
from transfer_review.review import encode, sha

from .feedback import aggregate
from .plan import limits
from .worker_io import worker

NOOP = b"""# Original action 0, diagnostic only.
def respond(timestep):
    assert len(timestep['observation']['symbolic_obs']) == 39
    return None if timestep['step_type'] == 2 else 0
"""


def interact(native, item, send):
    env = native.environment(item)

    def decide(ts):
        return send(json.loads(native.encode_timestep(ts)))

    def finish(ts):
        require(decide(ts) is None, "Action after terminal timestep")

    totals, actions = native.interact(env, decide, finish)
    require(len(actions) == 200 and len(totals) == 10, "Trial boundaries")
    return sum(totals), actions


def simulate():
    assets.check_dependencies()
    assets.activate(Path("/native/cache"))
    from protocols.alchemy import native

    episodes = native.fixed_episodes()

    def exchange(request):
        sys.stdout.buffer.write(encode(request) + b"\n")
        sys.stdout.buffer.flush()
        return json.loads(sys.stdin.buffer.readline())

    for key in limits("alchemy", "dev"):
        item = episodes[int(key.split("-")[-1])]
        score, actions = interact(native, item, exchange)
        print(json.dumps({"return": score, "count": len(actions)}), flush=True)


def evaluate(cache, program):
    cmd = [
        "docker",
        "run",
        "--rm",
        "--platform=linux/arm64",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--tmpfs",
        "/tmp:mode=1777",
        "-i",
        "-v",
        f"{REPO}:/source:ro",
        "-w",
        "/source",
        "-v",
        f"{cache / 'alchemy'}:/native:ro",
        "-v",
        f"{cache / 'alchemy-linux/deps'}:/deps:ro",
        "-e",
        "PYTHONPATH=/deps",
        "python:3.11.18-slim-bookworm",
        "python",
        "-B",
        "-m",
        "transfer_v2.alchemy",
        "--native",
    ]
    scores = {}
    calls = 0
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for key, cap in limits("alchemy", "dev").items():
                with worker(program) as send:
                    for pos in range(cap + 1):
                        msg = json.loads(proc.stdout.readline())
                        require(
                            set(msg) == {"step_type", "reward", "discount", "observation"}
                            and msg["step_type"] == (0 if pos == 0 else 2 if pos == cap else 1),
                            "Timestep fields or order",
                        )
                        value = send(msg)
                        if pos == cap:
                            require(value is None, "Reply after last step")
                        else:
                            require(type(value) is int and 0 <= value <= 39, "Action domain")
                            if program == NOOP:
                                require(value == 0, "Null probe")
                        proc.stdin.write(encode(value) + b"\n")
                        proc.stdin.flush()
                row = json.loads(proc.stdout.readline())
                require(row["count"] == cap, "Incomplete episode")
                scores[key] = row["return"]
                calls += row["count"]
                if len(scores) % 50 == 0:
                    print("Dev episodes", len(scores), flush=True)
        finally:
            proc.stdin.close()
        require(not proc.stdout.read() and proc.wait() == 0, "Environment failed")
    return {
        "task": "alchemy",
        "program": sha(program),
        "dev_episodes": len(scores),
        "actions": calls,
        "feedback": aggregate("alchemy", scores),
        "model_calls": 0,
        "test_evaluations": 0,
    }


if __name__ == "__main__":
    if sys.argv[1:] == ["--native"]:
        simulate()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--cache", type=Path, required=True)
        parser.add_argument("--out", type=Path)
        args = parser.parse_args()
        publish(evaluate(args.cache.resolve(), NOOP), args.out)
