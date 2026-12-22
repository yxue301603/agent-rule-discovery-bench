"""Second-pass audit from native tables. No reuse of the staged split writer."""

import argparse
from collections import Counter
import csv
from pathlib import Path
from zipfile import ZipFile
import json

from protocols.hpob.run import SPLITS
from transfer_review.checks.common import REPO, digest, index, publish, require, lock_input
from transfer_review.checks.folds import arff, INPUTS
from transfer_review.checks.m4 import numeric, PERIODS
from transfer_review.checks.nab import reader
from .projections import check


def movie(cache, area):
    source = cache / "movielens/ml-100k-selection.zip"
    lock_input(source)
    counts = {}
    with ZipFile(source) as z:

        def rated(file):
            for line in z.read("ml-100k/" + file).splitlines():
                yield tuple(int(s) for s in line.split()[:3])

        for i in range(1, 6):
            dev = {r[:2] for r in rated(f"u{i % 5 + 1}.test")}
            official = list(rated(f"u{i}.base"))
            expected = [r for r in official if r[:2] not in dev]
            with (area / f"u{i}" / "history.csv").open(newline="", encoding="utf8") as f:
                inp = csv.reader(f)
                require(next(inp) == ["user", "movie", "rating"], "MovieLens fields")
                visible = [tuple(map(int, r)) for r in inp]
            require(
                len(official) == 80000
                and len(dev) == 20000
                and len(visible) == 60000
                and visible == expected,
                "MovieLens non-Fit values or original order lost",
            )
            counts[str(i)] = len(visible)
    return counts


def sat(cache, area):
    source = cache / "aslib"
    require(all(digest(source / name) == h for name, h in INPUTS.items()), "ASlib file change")
    folds = {r["instance_id"]: int(r["fold"]) for r in arff(source, "cv")}
    require(len(folds) == 1167, "Invalid SAT scenario")
    counts = []
    for i in range(1, 11):
        # Reconstruct the original outer fold and the next three inner folds.
        eligible = {k for k, outer in folds.items() if (outer - i) % 10 not in (0, 1, 2, 3)}
        for kind in ("feature_values", "feature_runstatus", "feature_costs", "algorithm_runs"):
            raw = arff(source, kind)
            expected = (tuple(r.values()) for r in raw if r["instance_id"] in eligible)
            found = set()
            with (area / str(i) / (kind + ".arff")).open(encoding="utf8") as f:
                for line in f:
                    if line.strip().lower() == "@data":
                        break
                for row, values in zip(csv.reader(f), expected, strict=True):
                    require(tuple(row) == values, "ASlib training record mismatch")
                    found.add(row[0])
            require(found == eligible, "Unexpected ASlib outer fold overlap")
        counts.append(len(eligible))
    return counts


def streams(cache, area):
    wanted = {r["case_id"] for r in index("nab") if r["part"] == "fit"}
    with ZipFile(cache / "nab/nabsrc.zip") as z:
        source = reader(z)
        items = Counter(source("data/" + name) for name in wanted)
    actual = Counter(f.read_bytes() for f in area.glob("*.csv"))
    require(actual == items and len(wanted) == 23, "NAB raw rows or streams changed")
    return sum(v * len(k.decode("utf-8-sig").splitlines()[1:]) for k, v in actual.items())


def m4(cache, area):
    lengths = {"Yearly": 6, "Quarterly": 8, "Monthly": 18, "Weekly": 13, "Daily": 14, "Hourly": 48}
    count = 0
    minima = {}
    seen = set()
    for name in PERIODS:
        h = lengths[name]
        train = cache / "m4" / (name + "Train.csv")
        lock_input(train)
        low = float("inf")
        with (area / (name + ".csv")).open(encoding="utf8", newline="") as f:
            for (key, history), row in zip(numeric(train), csv.reader(f), strict=True):
                require(
                    key not in seen
                    and row[0] == key
                    and len(row) == len(history) - h + 1
                    and list(map(float, row[1:])) == history[:-h],
                    "M4 input tail or order changed",
                )
                count += len(row) - 1
                low = min(low, min(history[-h:]))
                seen.add(key)
        minima[name] = low
    require(len(seen) == 100000 and count == 22724330, "Invalid M4 coverage")
    return dict(fit_points=count, series=len(seen), dev_minimum_by_frequency=minima)


def hpob(cache, area):
    file = "meta-train-dataset.json"
    require(digest(area / file) == digest(cache / "hpob" / file) == SPLITS[file], "Different HPO-B table")
    data = json.loads((area / file).read_bytes())
    pairs = {f"{sid}/{did}": table for sid, values in data.items() for did, table in values.items()}
    expected = {r["group"] for r in index("hpob") if r["part"] == "fit"}
    require(
        set(pairs) == expected
        and all(set(t) == {"X", "y"} and len(t["X"]) == len(t["y"]) for t in pairs.values()),
        "HPO-B table",
    )
    return dict(pairs=len(pairs), rows=sum(len(t["X"]) for t in pairs.values()))


def audit(home):
    base = home / "bench-results/materials"
    data = base / "fit"
    cache = home / "bench-cache"
    meta = check(home, base)
    out = {}
    for task, fn in [("aslib", sat), ("movielens", movie), ("nab", streams), ("m4", m4), ("hpob", hpob)]:
        out[task] = fn(cache, data / task)
        print(task, "reread", flush=True)
    return dict(
        scope="Host-side Fit audit only. Never combine different outer folds.",
        materials=meta,
        verified=out,
        model_calls=0,
        selected_outer=None,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    publish(audit(args.home.resolve()), args.out)
