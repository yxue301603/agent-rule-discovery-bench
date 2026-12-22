"""Dev-only native NAB audit. The optional no-match interpretation is not enabled."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
import io
from itertools import chain
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from transfer_review.checks.nab import reader, scorer, calibration
from transfer_review.checks.common import index, require, publish


def normalize(raw_scores, no_alarm, perfect):
    """Use one denominator for the whole evaluated split, including normal-only streams."""
    require(len(raw_scores) == len(no_alarm) == len(perfect) > 0, "NAB stream coverage")
    raw = math.fsum(raw_scores)
    baseline = math.fsum(no_alarm)
    maximum = math.fsum(perfect)
    require(maximum > baseline, "NAB score is undefined without any windows")
    return dict(
        raw=raw, null=baseline, perfect=maximum, normalized=100 * (raw - baseline) / (maximum - baseline)
    )


def candidate_if_unmatched(sweep, record, threshold):
    """Hypothesis for discussion. Preserve a frozen threshold, do not optimize again."""
    require(math.isfinite(threshold) and 0 <= threshold <= 1.1, "Unexpected threshold")
    answer = sweep.scoreDataSet(*record, threshold)[1]
    if answer is not None:
        return answer
    options = sweep.calcScoreByThreshold(sweep.calcSweepScore(*record))
    require(options and threshold < options[-1].threshold <= 1.0, "Not the all-positive lower-edge case")
    return options[-1]


def audit(data):
    with ZipFile(data / "nabsrc.zip") as z, TemporaryDirectory() as tmp:
        raw = reader(z)
        mod = scorer(raw, tmp)
        profiles = json.loads(raw("config/profiles.json"))
        windows = json.loads(raw("labels/combined_windows.json"))
        streams = []
        preheat = Counter()
        lengths = Counter()
        for row in index("nab"):
            count = int(row["native_or_project_limit"])
            lengths[row["part"]] += count
            preheat[row["part"]] += min(750, int(count * 0.15))
            if row["part"] != "dev":
                continue
            key = row["case_id"]
            folder, name = key.split("/")
            entries = csv.DictReader(
                io.StringIO(raw(f"results/ARTime/{folder}/ARTime_{name}").decode("utf-8-sig"))
            )
            times, scores = zip(
                *((datetime.fromisoformat(r["timestamp"]), float(r["anomaly_score"])) for r in entries),
                strict=True,
            )
            bounds = tuple(tuple(datetime.fromisoformat(v) for v in pair) for pair in windows[key])
            require(len(times) == count == len(scores), "Wrong Dev vector")
            streams.append((times, scores, bounds, key))
        require(len(streams) == 18, "Expected 18 Dev streams")
        thresholds = calibration(data, {key: x for t, x, w, key in streams})
        profiles_out = {}
        demo = Counter()
        for name, config in profiles.items():
            sw = mod.Sweeper(probationPercent=0.15, costMatrix=config["CostMatrix"])
            points = list(chain.from_iterable(sw.calcSweepScore(*d) for d in streams))
            choices = sw.calcScoreByThreshold(points)
            best = max(z.score for z in choices)
            maximizers = [z.threshold for z in choices if z.score == best]
            threshold = thresholds[name]
            require(threshold == max(maximizers), "Different tie policy")
            diffs = []
            original = []
            nullrows = csv.DictReader(
                io.StringIO(raw("results/null/null_" + name + "_scores.csv").decode("utf-8-sig"))
            )
            null = {row["File"]: float(row["Score"]) for row in nullrows}
            matrix = config["CostMatrix"]
            for t, x, w, key in streams:
                native = sw.scoreDataSet(t, x, w, key, threshold)[1]
                require(native is not None, "Unexpected archived Dev edge case")
                original.append(native.score)
                require(null[key] == -len(w) * matrix["fnWeight"], "Native null denominator")
                binary = [int(v >= threshold) for v in x]
                same = sw.scoreDataSet(t, binary, w, key, 1.0)[1]
                require(same is not None, "No binary score")
                diffs.append(abs(native.score - same.score))
            summary = normalize(
                original,
                [null[key] for *_, key in streams],
                [len(w) * matrix["tpWeight"] for _, _, w, key in streams],
            )
            profiles_out[name] = dict(
                threshold=threshold,
                sweep_rows=len(choices),
                ties=len(maximizers),
                split_normalization=summary,
                max_abs_difference_vs_same_alarm_set=max(diffs),
            )
            # These synthetic sequences probe the lower boundary and ties only.
            times = [datetime(2000, 1, 1) + timedelta(days=k) for k in range(20)]
            for ws in [[], [(times[6], times[13])]]:
                for values in [[0.6] * 20, [0.2, 0.8, 0.9, 0.4] * 5, [0.0, 1.0, 0.4, 0.7] * 5]:
                    data_row = (times, values, ws, "unit")
                    for tau in [0, 0.1, 0.2, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1]:
                        native = sw.scoreDataSet(*data_row, tau)[1]
                        selected = candidate_if_unmatched(sw, data_row, tau)
                        alarms = [int(v >= tau) for v in values]
                        equivalent = sw.scoreDataSet(times, alarms, ws, "unit", 1.0)[1]
                        require(
                            math.isclose(selected.score, equivalent.score, rel_tol=1e-12, abs_tol=1e-12),
                            "Unit-test alarm set does not match",
                        )
                        demo["n"] += 1
                        if native is None:
                            require(all(alarms[3:]), "Was not the all-alarm case")
                            demo["unmatched"] += 1
        return dict(
            scope="Dev archived detector outputs plus synthetic edge checks only",
            dev_windows=sum(len(w) for t, x, w, key in streams),
            dev_no_windows=sum(not w for t, x, w, key in streams),
            candidate_enabled=False,
            dev_profiles=profiles_out,
            points=lengths,
            warmup=preheat,
            scored={k: v - preheat[k] for k, v in lengths.items()},
            synthetic_boundary_checks=demo,
            model_calls=0,
            fresh_test_calls=0,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    publish(audit(args.data), args.out)
