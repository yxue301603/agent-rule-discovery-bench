"""Compare the paper's per-run limit with the recorded costs in one public PBO archive.
Only historical RT/FV matrices are read. The two budget conventions are reported separately.
"""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal
from math import isfinite
from pathlib import Path

from preflight.ioh_history import HISTORY, verify
from preflight.ioh_xdr import datasets, TARGETS
from transfer_review.checks.common import digest, publish, require

COMMIT = "5456073dca24564dc7f237d164c2d87bb3c0b561"


def matrix(row, name):
    (height, width), labels, values = row[name]
    require(height * width == len(values) and width == 11, "Expected eleven runs")
    ticks = list(map(float, labels))
    require(len(ticks) == height and ticks == sorted(ticks), "Unexpected matrix order")
    # Serialized R matrices are column-major.
    return ticks, [values[j : j + height] for j in range(0, len(values), height)]


def inspect(rows, n):
    # Paper §5.1–5.2 uses B on every failure. IOHanalyzer@aa2ae34 R/stats.R
    # SP substitutes the archived maxRT for each missing first hitting time.
    budget = (5 if n == 625 else 100) * n * n
    counts = Counter(empty_RT=0, first_hits_above_limit=0)
    changed, incomplete = [], []
    by_func = defaultdict(list)
    for row in rows:
        if int(row["DIM"][0]) != n:
            continue
        alg, f = row["algId"][0], int(row["funcId"][0])
        levels, rt = matrix(row, "RT")
        _, fv = matrix(row, "FV")
        target = TARGETS[n][f - 1]
        level = bisect_left(levels, target)
        counts["algorithm_function_pairs"] += 1
        firsts, recorded, final, unknown = [], [], [], []
        for j, column in enumerate(rt):
            require(fv[j][-1] == row["finalFV"][j], "FV and finalFV disagree")
            max_rt = row["maxRT"][j]
            counts["runs"] += 1
            counts["above_limit_maxRT"] += int(max_rt > budget)
            achieved = [(score, t) for score, t in zip(levels, column, strict=True) if isfinite(t)]
            require(all(0 < t <= max_rt for _, t in achieved), "Unexpected RT or maxRT")
            if not achieved:
                unknown.append(int(row["instance"][j]))
                counts["empty_RT"] += 1
                continue
            require(achieved[-1][0] == fv[j][-1], "RT and FV disagree")
            retained = next(score for score, t in reversed(achieved) if t <= budget)
            final.append(retained)
            counts["lower_final_score_at_limit"] += int(retained < fv[j][-1])
            t = column[level] if level < len(levels) else None
            if t is not None and isfinite(t):
                counts["first_hits_above_limit"] += int(t > budget)
                firsts.append(t)
            else:
                recorded.append(max_rt)
        counts["first_hits"] += len(firsts)
        counts["recorded_misses"] += len(recorded)
        # A missing trace cannot raise this algorithm's second-smallest value
        # above the second-smallest known value. Bound its effect without filling it in.
        a, b = sorted(final)[:2]
        by_func[f].append((not unknown, (4 * Decimal(str(a)) + Decimal(str(b))) / 5))
        if unknown:
            incomplete.append(dict(algorithm=alg, function=f, instances=unknown, known_hits=len(firsts)))
        elif not firsts:
            counts["no_hits"] += 1
        else:
            counts["finite_ERT"] += 1
            paper_cost = sum(firsts) + len(recorded) * budget
            archive_cost = sum(firsts) + sum(recorded)
            if archive_cost != paper_cost:
                changed.append(
                    dict(
                        algorithm=alg,
                        function=f,
                        hits=len(firsts),
                        paper_ERT=paper_cost / len(firsts),
                        archive_ERT=archive_cost / len(firsts),
                    )
                )
    for f, target in enumerate(TARGETS[n], 1):
        vals = by_func[f]
        require(len(vals) == 12, "Incomplete algorithm roster")
        lower = max(v for complete, v in vals if complete)
        upper = max(v for complete, v in vals)
        require(lower == upper == Decimal(str(target)), "Budget changes the reconstructed target")
    require(not counts["first_hits_above_limit"], "First target hit after the paper limit")
    return dict(
        budget=budget,
        counts=dict(counts),
        matching_targets_after_cap=len(by_func),
        different_finite_ERT=changed,
        incomplete_ERT=incomplete,
    )


def audit(refs):
    path = refs / f"history-{COMMIT[:7]}.rds"
    require(verify(path, *HISTORY[COMMIT]), "Changed historical PBO data")
    _, rows = datasets(path, traces=True)
    return dict(
        commit=COMMIT,
        sha256=digest(path),
        dimensions={n: inspect(rows, n) for n in TARGETS},
        scope="Published Table 1 only, 64 and 625. No new trials. Empty RT columns are unknown, not misses.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refs", required=True, type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    publish(audit(args.refs), args.out)
