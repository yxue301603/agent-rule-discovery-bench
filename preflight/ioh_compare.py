"""Cross-check the independent R and Python reads without changing official targets."""

import argparse
from math import ulp
import json
from pathlib import Path
from .ioh_xdr import TARGETS
from transfer_review.checks.common import digest, rows, publish, require


def compare(results, cache):
    ref = json.loads((results / "ioh-xdr.json").read_bytes())["archives"]
    lines = list(rows(results / "ioh-R/ioh-R.csv"))
    require(
        len(lines) == len({(r["file"], r["n"], r["f"]) for r in lines}) == 3 * 4 * 23, "Incomplete archive"
    )
    answer = {}
    for name, expected in ref.items():
        require(digest(cache / "refs" / name) == expected["sha256"], "Archived file changed")
        selected = [r for r in lines if r["file"] == name]
        dims = expected["dimensions"]
        deviations = []
        targets = []
        worst = 0
        for r in selected:
            n, f = int(r["n"]), int(r["f"])
            d = dims[str(n)]
            require(
                [int(s) for s in r["instance_panel"].split("-")] == expected["instance_ids"], "Instance set"
            )
            require(float(r["maximum"]) == d["max_finalFV"][f - 1], "FV mismatch")
            if n not in TARGETS:
                require(not r["analyzer_target"], "Unpublished target")
                continue
            native = float(r["analyzer_target"])
            separate = d["retrospective_max_q02"][f - 1]
            difference = abs(native - separate)
            # Numerical implementation test only, never a stopping tolerance.
            require(difference <= max(ulp(native), ulp(separate)), "R vs decimal reconstruction")
            worst = max(worst, difference)
            targets.append((n, f, native))
            if native != TARGETS[n][f - 1]:
                deviations.append((n, f, native))
        missing = sum(int(v["unknown_runtime"]) for v in selected)
        over = sum(int(v["over_limit"]) for v in selected)
        require(
            over
            == sum(int(t[-1]) for d in dims.values() for t in d["maxRT_above_budget_alg_excess_count"]),
            "Runtime count",
        )
        require(
            missing == sum(len(d["missing_maxRT_alg_f_run"]) for d in dims.values()), "Missing runtimes"
        )
        require(
            len(targets) == 46 and sum(int(r["methods"]) for r in selected) == expected["rows"], "Methods"
        )
        answer[name] = dict(
            rows=expected["rows"],
            runs=sum(int(r["observations"]) for r in selected),
            maxRT_above_paper=over,
            missing_maxRT=missing,
            table_entries=46,
            R_raw_float_mismatches=deviations,
            exact_decimal_q02_matches=46 - sum(len(d.get("q02_differences", [])) for d in dims.values()),
            decimal_disagreements={
                n: d["q02_differences"] for n, d in dims.items() if d.get("q02_differences")
            },
            max_abs_R_vs_decimal=worst,
        )
    return dict(
        archives=answer,
        model_calls=0,
        fresh_test_calls=0,
        source="IOHanalyzer aa2ae34 C_quantile and get_target_FV with base R table built from each last FV row, matching finalFV. Not a decision to replace target values.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    publish(compare(a.results, a.cache), a.out)
