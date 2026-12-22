"""Cross-check forecasts, Dev scores and boundaries with M4's R implementation.
No official future values are inputs to this script.
"""

import argparse
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import math
from pathlib import Path

from transfer_review.checks.common import digest, index, publish, require, rows, lock_input
from transfer_review.checks.m4 import naive2, numeric, PERIODS, REFERENCE_SHA


def diagnostic(v):
    # Can decimal representation account for the observed discrepancy?
    # This is solely a diagnostic, not a rule for prediction or scoring.
    raw = Decimal(format(v, ".15g"))
    return float(raw.quantize(Decimal(1).scaleb(raw.adjusted() - 9), rounding=ROUND_HALF_UP))


def audit(cache, run):
    import numpy as np

    info = {r["M4id"]: r for r in rows(cache / "refs/m4-M4-info.csv")}
    ref = cache / "m4/submission-Naive2.csv"
    require(digest(ref) == REFERENCE_SHA, "Naive2 reference")
    published = dict(numeric(ref))
    manifest = {r["series_id"]: r for r in index("m4")}
    require(
        len(info) == len(manifest) == 100000 and manifest.keys() == info.keys() == published.keys(),
        "M4 panel",
    )
    discrepancies = []
    allsmape = []
    seen = set()
    by_freq = {}
    for name, period in PERIODS.items():
        stat = Counter()
        gaps = Counter()
        train = cache / "m4" / (name + "Train.csv")
        lock_input(train)
        source = run / (name + ".csv")
        for (key, values), record in zip(numeric(train), rows(source), strict=True):
            require(key == record["id"] and key not in seen and len(values) == int(record["n"]), "Ordering")
            seen.add(key)
            row, meta = manifest[key], info[key]
            h = int(row["horizon"])
            require(
                row["frequency"] == meta["SP"] == name
                and period == int(meta["Frequency"])
                and h == int(meta["Horizon"])
                and int(row["fit_last"]) == len(values) - h
                and int(row["dev_last"]) == len(values)
                and int(row["test_first"]) == 1 + len(values),
                "Boundary " + key,
            )
            x = np.array(values)
            fit, dev = x[:-h], x[-h:]
            stat["series"] += 1
            stat["points_each_origin"] += h
            for stage, arr in (("dev", fit), ("full", x)):
                r = np.array([float(record[stage + str(i + 1)]) for i in range(h)])
                p = naive2(arr, h, period)
                require(np.isfinite(r).all() and np.isfinite(p).all(), "Forecast")
                gaps[stage + "_max_abs_R_vs_python"] = max(
                    gaps[stage + "_max_abs_R_vs_python"], float(np.max(abs(p - r)))
                )
                gaps[stage + "_max_relative_R_vs_python"] = max(
                    gaps[stage + "_max_relative_R_vs_python"], float(np.max(abs(p - r) / abs(r)))
                )
                stat[stage + "_unequal_as_float"] += int(np.count_nonzero(p != r))
                if stage == "dev":
                    actual = float(record["smape"])
                    allsmape.append(actual)
                    smape = float((200 * abs(p - dev) / (abs(dev) + abs(p))).mean())
                    gaps["dev_smape_max_abs_difference"] = max(
                        gaps["dev_smape_max_abs_difference"], abs(actual - smape)
                    )
                    scale = float(abs(fit[period:] - fit[:-period]).mean())
                    if scale == 0:
                        require(record["mase"] in ("NaN", "Inf", "NA"), "Zero MASE denominator")
                        discrepancies.append({"series": key, "R_MASE": record["mase"]})
                        stat["zero_dev_mase_denominator"] += 1
                    else:
                        mase = float((abs(p - dev) / scale).mean())
                        require(math.isfinite(float(record["mase"])), "Finite MASE")
                        gaps["dev_mase_max_abs_difference"] = max(
                            gaps["dev_mase_max_abs_difference"], abs(float(record["mase"]) - mase)
                        )
                else:
                    official = published[key]
                    for label, fc in (("R", r), ("python", p)):
                        stat[label + "_different_at_10g"] += sum(
                            float(format(t, ".10g")) != b for t, b in zip(fc, official, strict=True)
                        )
                        stat[label + "_different_decimal_diagnostic"] += sum(
                            diagnostic(t) != b for t, b in zip(fc, official, strict=True)
                        )
        by_freq[name] = dict(**stat, **gaps, R_output_sha256=digest(source))
        print(name, stat["series"], flush=True)
    require(seen == manifest.keys(), "Coverage")
    return dict(
        by_frequency=by_freq,
        official_test_targets_opened=False,
        dev_series=len(seen),
        dev_smape_R=math.fsum(allsmape) / len(allsmape),
        undefined_dev_MASE=discrepancies,
        dev_OWA=None,
        comparison="Raw differences. Decimal conversion with 15 then 10 significant digits and half up is a representation diagnostic only.",
        R_source=digest(cache / "refs/m4-official.R"),
        forecast_naive=digest(cache / "refs/forecast/naive.R"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    publish(audit(args.cache, args.run), args.out)
