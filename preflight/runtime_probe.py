"""Small offline checks for the worker. No COCO benchmark objective or model.

The fixture is a counter with constant output, never used for scoring. This
checks the real process boundary and the charge for any final evaluation.
"""

from pathlib import Path
import argparse
import json

from transfer_review.checks.common import REPO, digest, publish, require
from .development import optimize
from .bridge import CONTRACTS

BEGIN = """import numpy as np
import scipy
def fmin(fun,x0):
    assert np.__version__=="2.5.5" and scipy.__version__=="1.16.3"
    print("enter",fun.evaluations)
"""
EXAMPLES = {
    "return_only": (BEGIN + "    return x0\n", 1),
    "duplicate": (BEGIN + "    fun(x0)\n    print('repeat')\n    return x0\n", 2),
    "one_left": (BEGIN + "    for _ in range(199): fun(x0)\n    return x0\n", 200),
    "at_cap": (BEGIN + "    for _ in range(200): fun(x0)\n    return x0\n", 200),
    "over_cap": (BEGIN + "    for _ in range(201): fun(x0)\n    return x0\n", 200),
}


class Counter:
    dimension, number_of_objectives, number_of_constraints = 2, 1, 0
    initial_solution = [0.0, 0.0]
    lower_bounds, upper_bounds = [-5.0, -5.0], [5.0, 5.0]
    final_target_hit = False

    def __init__(self):
        self.evaluations = 0

    def __call__(self, point):
        require(point == self.initial_solution, "Unexpected callback point")
        self.evaluations += 1
        return 1.0


def check(home, folder, *, verify):
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
    results = {}
    for name, (source, expected) in EXAMPLES.items():
        source_file = folder / (name + ".py")
        if not verify:
            with source_file.open("x", encoding="utf8") as fp:
                fp.write(source)
            p = Counter()
            stats = optimize(
                home / "bench-cache", source_file, p, p.initial_solution, 100 * p.dimension, folder, name
            )
            require(
                p.evaluations == stats["calls"] == expected and stats["first_hit"] is None, "Callback count"
            )
        require(source == source_file.read_text(), "Probe changed")
        diag = (folder / "diagnostics" / (name + ".log")).read_text()
        log = (folder / "steps" / (name + ".jsonl")).read_bytes()
        observed = [json.loads(b) for b in log.splitlines()]
        require(
            observed
            == [
                dict(x=[0.0, 0.0], y=1.0, evaluations=i, final_target_hit=False)
                for i in range(1, expected + 1)
            ],
            "Unexpected public log",
        )
        require(
            "enter 0" in diag
            and ("repeat" in diag) == (name == "duplicate")
            and b"enter" not in log
            and b"repeat" not in log,
            "Host diagnostic not isolated",
        )
        results[name] = len(observed)
    receipt = dict(
        kind="Constant mock. No benchmark tasks.",
        recorded_calls=results,
        host_only_logs=True,
        worker=digest(CONTRACTS / "worker.py"),
        test_evaluations=0,
        model_calls=0,
    )
    if verify:
        require(receipt == json.loads((folder / "summary.json").read_bytes()), "Counter receipt changed")
    else:
        publish(receipt, folder / "summary.json")
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=REPO.parent)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    a = parser.parse_args()
    print(check(a.home.resolve(), a.out.resolve(), verify=a.verify))
