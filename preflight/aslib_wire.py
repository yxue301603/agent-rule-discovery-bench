"""Rehearse OASC feature delivery, without selecting a solver or outer fold."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import subprocess

from transfer_review.checks.common import REPO, require, index, digest, publish
from transfer_review.review import encode, sha
from .aslib_check import prepare

PROBE = Path(__file__).with_name("aslib_probe.py")


def exercise(cache):
    scenario = prepare(cache)
    steps = scenario.feature_steps_default
    meta = scenario.feature_group_dict
    require(
        steps == ["Pre", "Basic", "KLB", "CG"] and scenario.algorithm_cutoff_time == 1200,
        "Unexpected ASlib settings",
    )
    tasks = list(index("aslib"))
    result = []
    for outer in range(1, 11):
        cmd = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--platform=linux/arm64",
            "-i",
            "--network",
            "none",
            "--cap-drop",
            "ALL",
            "--read-only",
            "--user",
            "65534:65534",
            "--tmpfs",
            "/tmp:mode=1777",
            "-v",
            str(PROBE.resolve()) + ":/probe.py:ro",
            "-w",
            "/tmp",
            "python:3.11.18-slim-bookworm",
            "python",
            "-I",
            "-B",
            "-u",
            "/probe.py",
        ]
        count = Counter()
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:

            def receive(msg, process=worker):
                line = encode(msg) + b"\n"
                process.stdin.write(line)
                process.stdin.flush()
                request, check = json.loads(process.stdout.readline())
                require(check == sha(line), "Incorrect feature payload")
                return request

            try:
                for row in tasks:
                    if row["outer" + str(outer)] != "dev":
                        continue
                    key = row["case_id"]
                    count["dev_instances"] += 1
                    budget = 0
                    needed = receive(dict(steps=steps, cutoff=scenario.algorithm_cutoff_time))
                    done = []
                    while needed is not None:
                        require(
                            needed == steps[len(done)]
                            and set(meta[needed].get("requires") or []) <= set(done),
                            "Wrong feature dependency",
                        )
                        status = scenario.feature_runstatus_data.at[key, needed]
                        cost = float(scenario.feature_cost_data.at[key, needed])
                        require(math.isfinite(cost) and cost >= 0, "Missing reader cost")
                        budget += cost
                        outputs = {}
                        stop = status == "presolved" or budget >= scenario.algorithm_cutoff_time
                        if not stop:
                            for name in meta[needed]["provides"]:
                                x = float(scenario.feature_data.at[key, name])
                                outputs[name] = None if math.isnan(x) else x
                        nxt = receive(
                            dict(group=needed, cost=cost, status=status, elapsed=budget, values=outputs)
                        )
                        done.append(needed)
                        count["feature_requests"] += 1
                        if stop:
                            require(nxt is None, "Feature request after stopping")
                            count[
                                "presolved" if status == "presolved" and budget <= 1200 else "cutoff"
                            ] += 1
                        elif len(done) == len(steps):
                            require(nxt is None, "Beyond default")
                            count["solver_choice_reached"] += 1
                        else:
                            require(nxt is not None, "Unexpected stop")
                        needed = nxt
            finally:
                worker.stdin.close()
            require(not worker.stdout.read() and worker.wait() == 0, "Observer status")
        require(
            count["dev_instances"] == count["presolved"] + count["cutoff"] + count["solver_choice_reached"],
            "Feature counts",
        )
        result.append(dict(outer=outer, **count))
        print(outer, count, flush=True)
    require(sum(q["dev_instances"] for q in result) == 3 * 1167, "Wrong fold selection")
    return dict(
        task="aslib",
        worker=digest(PROBE),
        examples=result,
        selected_outer=None,
        model_calls=0,
        scope="Feature delivery only, no solver selection or solving. OASC sequence remains a candidate.",
        new_test_predictions=0,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    publish(exercise(a.home.resolve() / "bench-cache"), a.out)
