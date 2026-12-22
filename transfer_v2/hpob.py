"""HPO-B v3, validation only. Run the unchanged upstream loop with a fixed probe.

The upstream constructor opens the Test set even for other modes. Bypass it and
bind only the validation split to the attribute read by evaluate(). Never let
the candidate inspect the handler. This in-process check is for trusted probes.
"""

import argparse
import json
import math
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from protocols.hpob.run import (
    FILES,
    SEEDS,
    SPLITS,
    TRIALS,
    Record,
    module,
    regret_curves,
    verify_row,
)
from transfer_review.checks.common import digest, index, publish, require


class FirstPending:
    """Transport fixture, not a proposed policy or a baseline score."""

    def observe_and_suggest(self, *, X_obs, y_obs, X_pen):
        require(len(X_obs) == len(y_obs) >= 5 and len(X_pen) > 0, "Bad callback")
        return 0


def dev_tables(data):
    names = (
        "hpob_handler.py",
        "bo-initializations.json",
        "meta-validation-dataset.json",
    )
    for name in names:
        require(digest(data / name) == (FILES | SPLITS)[name], "Changed HPO-B input")
    tables = json.loads((data / names[2]).read_bytes())
    starts = json.loads((data / names[1]).read_bytes())
    pairs = {s + "/" + d for s, datasets in tables.items() for d in datasets}
    require(pairs == {r["group"] for r in index("hpob") if r["part"] == "dev"}, "Dev split")
    return tables, starts


def bounds(table, starts):
    """Largest feasible number of new calls, allowing ties and an initial hit."""
    y = [v[0] for v in table["y"]]
    n = len(y)
    require(n == len(table["X"]) >= TRIALS + 5 and all(map(math.isfinite, y)), "Bad table")
    lo, hi = min(y), max(y)
    if lo != hi:
        y = [(v - lo) / (hi - lo) for v in y]
        n_best = y.count(1.0)
    for seed in SEEDS:
        ids = starts[seed]
        require(
            len(ids) == len(set(ids)) == 5 and all(type(i) is int and 0 <= i < n for i in ids),
            "Bad original start",
        )
        if hi == lo:
            yield seed, None, None
            continue
        hit = any(y[i] == 1 for i in ids)
        yield seed, hit, (1 if hit else min(TRIALS, n - 5 - n_best + 1))


def replay(data, method=FirstPending, *, session=None):
    tables, starts = dev_tables(data)
    hp_class = module(data / "hpob_handler.py", "hpob_validation").HPOBHandler
    hp = hp_class.__new__(hp_class)
    hp.meta_test_data = tables
    hp.bo_initializations = starts
    rows = []
    counts = Counter()
    for s, datasets in tables.items():
        for d, table in datasets.items():
            counts["tables"] += 1
            for seed, hit, cap in bounds(table, starts[s][d]):
                if cap is None:
                    counts["undefined_starts"] += 1
                    continue
                action = session() if session is not None else nullcontext(method())
                key = (s, d, seed)
                with action as policy:
                    record = Record(policy)
                    curve = hp.evaluate(record, *key, n_trials=TRIALS)
                row = {"key": key, "offsets": record.offsets, "incumbent": list(map(float, curve))}
                # Independent replay of pending-index deletion, stop and padding.
                verify_row(hp, key, row)
                require(len(record.offsets) <= cap, "Start budget exceeded")
                rows.append(row)
                counts["initial_best"] += int(hit)
                counts["upper_bound"] += cap
                counts["new_queries"] += len(record.offsets)
    spaces, curve = regret_curves(rows)
    require(
        (
            len(spaces),
            len(rows),
            counts["tables"],
            counts["undefined_starts"],
            counts["initial_best"],
            counts["upper_bound"],
        )
        == (16, 450, 91, 5, 60, 39051),
        "Unexpected validation coverage",
    )
    by_space = {s: [] for s in spaces}
    for row in rows:
        by_space[row["key"][0]].append(1 - row["incumbent"][-1])
    means = [math.fsum(values) / len(values) for values in by_space.values()]
    require(math.fsum(means) / len(means) == curve[-1], "Space weight mismatch")
    return {
        "probe": method.__name__ if session is None else "isolated_callback",
        "model_calls": 0,
        "test_evaluations": 0,
        "task": "hpob",
        "split": "dev",
        "host_only": dict(counts),
        "feedback": {
            "terminal_regret": curve[-1],
            "valid_starts": len(rows),
            "spaces": len(spaces),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(replay(args.data), args.out)
