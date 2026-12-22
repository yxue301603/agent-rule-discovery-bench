"""NAB v2. Stream one record at a time. Fit windows unlock only after EOF.

The program receives no path, stream name, extrema, future samples or labels.
Thresholds live with the host. No Test labels or Test predictions are used.
"""

import argparse
import csv
import io
import json
import math
from datetime import datetime, timedelta
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from preflight.nab_verify import normalize
from preflight.predictions import probe
from transfer_review.checks.common import publish, require
from transfer_review.checks.nab import choose_thresholds, reader, scorer
from transfer_review.review import encode, sha

from .feedback import number, validate
from .plan import limits

NULL_PROBE = b"def score(point):\n    return 0.5\n"


def points(raw, key):
    src = csv.DictReader(io.StringIO(raw("data/" + key).decode("utf-8-sig")))
    for row in src:
        require(set(row) == {"timestamp", "value"}, "Unexpected input column")
        yield {"timestamp": row["timestamp"], "value": number(float(row["value"]))}


def stream(raw, key, part, send):
    expected = limits("nab", part)
    require(key in expected, "Wrong NAB stream or phase")
    scores = []
    for point in points(raw, key):
        v = number(send(point))
        require(0 <= v <= 1, "NAB score out of range")
        scores.append(v)
    require(len(scores) == expected[key], "NAB length")
    # Nothing about windows is read before this stream has completed.
    released = json.loads(raw("labels/combined_windows.json"))[key] if part == "fit" else None
    return scores, released


def evaluated(sweeper, item, threshold):
    """The native sweeper can return None below the smallest observed score."""
    require(0 <= number(threshold) <= 1.1, "Threshold outside the native sweep")
    row = sweeper.scoreDataSet(*item, threshold)[1]
    if row is not None:
        return number(row.score), False
    options = sweeper.calcScoreByThreshold(sweeper.calcSweepScore(*item))
    require(options and threshold < options[-1].threshold <= 1, "Undefined NAB score")
    times, values, windows, key = item
    alarms = [int(s >= threshold) for s in values]
    lower = [int(s >= options[-1].threshold) for s in values]
    start = min(750, int(len(values) * 0.15))
    require(alarms[start:] == lower[start:], "Different evaluated alarms")
    binary = sweeper.scoreDataSet(times, alarms, windows, key, 1.0)[1]
    require(
        binary is not None
        and math.isclose(binary.score, options[-1].score, rel_tol=1e-12, abs_tol=1e-12),
        "Binary replay mismatch",
    )
    return number(options[-1].score), True


def calibrate(data, predictions):
    """Lock on all Dev rows and return separate private and releasable records."""
    expected = limits("nab", "dev")
    require(predictions.keys() == expected.keys(), "Exact Dev roster required")
    with ZipFile(data / "nabsrc.zip") as z, TemporaryDirectory() as tmp:
        raw = reader(z)
        mod = scorer(raw, tmp)
        profiles = json.loads(raw("config/profiles.json"))
        windows = json.loads(raw("labels/combined_windows.json"))
        dev = []
        for key, n in expected.items():
            seq = tuple(number(v) for v in predictions[key])
            require(len(seq) == n and all(0 <= x <= 1 for x in seq), "Invalid score vector")
            times = tuple(datetime.fromisoformat(r["timestamp"]) for r in points(raw, key))
            bounds = tuple(tuple(datetime.fromisoformat(d) for d in w) for w in windows[key])
            dev.append((times, seq, bounds, key))
        thresholds = choose_thresholds(mod, profiles, dev)
        feedback = {}
        edges = {}
        for label, config in profiles.items():
            costs = config["CostMatrix"]
            sw = mod.Sweeper(probationPercent=0.15, costMatrix=costs)
            rows = sw.calcScoreByThreshold(list(chain.from_iterable(sw.calcSweepScore(*r) for r in dev)))
            require(
                thresholds[label] == max(rows, key=lambda r: (r.score, r.threshold)).threshold,
                "Native threshold tie mismatch",
            )
            scores = []
            fallbacks = 0
            for r in dev:
                value, fallback = evaluated(sw, r, thresholds[label])
                scores.append(value)
                fallbacks += int(fallback)
            edges[label] = fallbacks
            n = [len(row[2]) for row in dev]
            feedback[label] = normalize(
                scores, [-x * costs["fnWeight"] for x in n], [x * costs["tpWeight"] for x in n]
            )["normalized"]
        return {
            "thresholds": thresholds,
            "edge_cases": edges,
            "vectors_sha256": sha(encode(predictions)),
        }, validate("nab", feedback)


def check_roundoff(cache):
    """A below-minimum threshold raises all alarms. Reordering native sums can change the last bit."""
    with ZipFile(cache / "nab/nabsrc.zip") as src, TemporaryDirectory() as tmp:
        raw = reader(src)
        mod = scorer(raw, tmp)
        profiles = json.loads(raw("config/profiles.json"))
        times = tuple(datetime(2020, 1, 1) + timedelta(days=i) for i in range(16))
        scores = tuple((i + 1) / 17 for i in range(16))
        case = (times, scores, ((times[5], times[8]),), "synthetic")
        for entry in profiles.values():
            sw = mod.Sweeper(probationPercent=0.15, costMatrix=entry["CostMatrix"])
            value, fallback = evaluated(sw, case, 0.0)
            expected = sw.calcScoreByThreshold(sw.calcSweepScore(*case))[-1].score
            require(fallback and value == expected, "Preserve original native sum")
        return len(profiles)


def check(cache):
    predictions = {}
    roundoff_profiles = check_roundoff(cache)
    with ZipFile(cache / "nab/nabsrc.zip") as z:
        raw = reader(z)
        for part in ("fit", "dev"):
            for key in limits("nab", part):
                with probe(cache, "nab", NULL_PROBE) as send:
                    seq, released = stream(raw, key, part, send)
                require(
                    all(v == 0.5 for v in seq) and (released is not None) == (part == "fit"),
                    "Dev leakage or bad null response",
                )
                if part == "dev":
                    predictions[key] = seq
                else:
                    # One stream suffices to check the delayed Fit window release.
                    break
    private, feedback = calibrate(cache / "nab", predictions)
    require(
        set(feedback.values()) == {0.0} and set(private["thresholds"].values()) == {1.1},
        "Native null identity",
    )
    return {
        "task": "nab",
        "host_only": private,
        "feedback": feedback,
        "fit_streams": 1,
        "dev_streams": len(predictions),
        "dev_points": sum(map(len, predictions.values())),
        "probe": "constant 0.5",
        "program": sha(NULL_PROBE),
        "roundoff_profiles": roundoff_profiles,
        "model_calls": 0,
        "test_evaluations": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(check(args.cache.resolve()), args.out)
