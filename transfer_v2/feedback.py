"""The v2 validation boundary. Only aggregate, finite numeric fields cross it.

All paths, case IDs, hidden outcomes, native traces and failure diagnostics
stay with the host. Never call the legacy raw-curve sender from this module.
"""

import math
from collections import defaultdict
from functools import cache

from preflight.ioh_xdr import TARGETS
from protocols.boptest.run import KPI, has_supply
from transfer_review.checks.common import index, require

from .plan import limits

DIMS = (2, 3, 5, 10, 20, 40)
PRECISIONS = (10.0, 0.1, 0.0001, 1e-8)
PROFILES = ("standard", "reward_low_FP_rate", "reward_low_FN_rate")
SIMPLE = {
    "macro": "composite",
    "alchemy": "mean_return",
    "aslib": "mean_par10",
    "movielens": "rmse",
    "m4": "smape",
}


def number(x):
    require(type(x) in (float, int) and math.isfinite(x), "Expected a finite number")
    return x


def mean(values):
    values = tuple(map(number, values))
    require(values, "Empty denominator")
    return number(math.fsum(values) / len(values))


def bbob_key(d, delta):
    return f"d{d}_hit_{delta:g}".replace(".", "_").replace("-", "m")


@cache
def dev_ids(task):
    if task in ("movielens", "aslib"):
        return frozenset(r["case_id"] for r in index(task) if r["outer1"] == "dev")
    if task == "m4":
        return frozenset(r["series_id"] for r in index(task))
    if task == "hpob":
        return frozenset(r["group"] for r in index(task) if r["part"] == "dev")
    return frozenset(limits(task, "dev"))


def supply():
    """Map opaque per-building slots to each applicable KPI and expected count."""
    buildings = defaultdict(list)
    for key in sorted(dev_ids("boptest")):
        buildings[key.split("/")[0]].append(key)
    for i, (name, keys) in enumerate(sorted(buildings.items()), 1):
        for metric in KPI:
            if has_supply(name, metric):
                yield f"building{i}_{metric}", metric, keys


def fields(task):
    if task in SIMPLE:
        return {SIMPLE[task]}
    if task == "bbob":
        return {bbob_key(d, delta) for d in DIMS for delta in PRECISIONS}
    if task == "pbo":
        return {"n64_hit", "n625_hit"}
    if task == "hpob":
        return {"terminal_regret", "valid_starts", "spaces"}
    if task == "boptest":
        return {name + suffix for name, _, _ in supply() for suffix in ("_mean", "_count")}
    require(task == "nab", "Unknown task")
    return set(PROFILES)


def validate(task, values):
    require(
        type(values) is dict and set(values) == fields(task),
        "Extra or missing Dev fields",
    )
    for v in values.values():
        number(v)
    if task in ("bbob", "pbo"):
        n = 96 if task == "bbob" else 88
        require(
            all(0 <= v <= 1 and v == round(v * n) / n for v in values.values()),
            "Hit grid",
        )
        if task == "bbob":
            for d in DIMS:
                rates = [values[bbob_key(d, t)] for t in PRECISIONS]
                require(rates == sorted(rates, reverse=True), "Nested targets out of order")
    if task == "hpob":
        require(
            0 <= values["terminal_regret"] <= 1
            and values["valid_starts"] == 450
            and values["spaces"] == 16,
            "HPO-B coverage",
        )
    if task == "boptest":
        for key, _, rows in supply():
            require(
                values[key + "_count"] == len(rows),
                "Missing scenario for applicable KPI",
            )
    if task in ("movielens", "m4", "aslib"):
        require(values[SIMPLE[task]] >= 0, "Negative error or runtime")
    if task == "aslib":
        require(values["mean_par10"] <= 12000, "PAR10 ceiling")
    return dict(values)


def aggregate(task, scores):
    """Inputs are trusted scorer outputs keyed by the exact Dev index.

    Scalar outputs are per-start composites, whole episode returns, PAR10
    seconds, squared errors, or per-series mean sMAPE in percent. PBO consumes
    best *internal* values at stop. BOPTEST supplies the full native KPI map.
    """
    require(
        type(scores) is dict and scores.keys() == dev_ids(task),
        "Require the full Dev split once",
    )
    if task == "macro":
        groups = defaultdict(list)
        for k, value in scores.items():
            groups[k.split("/")[0]].append(value)
        require(
            len(groups) == 3 and all(len(v) == 2 for v in groups.values()),
            "Circuit seeds",
        )
        result = {"composite": mean(mean(values) for values in groups.values())}
    elif task == "pbo":
        hits = defaultdict(list)
        for key, value in scores.items():
            f, length, _ = key.split("/")
            n = int(length[1:])
            number(value)
            if n in TARGETS:
                hits[n].append(int(value >= TARGETS[n][int(f[1:]) - 1]))
        require(
            set(hits) == {64, 625} and all(len(v) == 88 for v in hits.values()),
            "PBO dimensions",
        )
        result = {f"n{n}_hit": mean(v) for n, v in hits.items()}
    elif task == "boptest":
        for k, values in scores.items():
            require(set(values) == set(KPI), "Native KPI columns")
            for metric, number_or_null in values.items():
                applicable = has_supply(k.split("/")[0], metric)
                require(applicable == (number_or_null is not None), "Unexpected supply mask")
        result = {}
        for label, metric, keys in supply():
            result[label + "_mean"] = mean(scores[k][metric] for k in keys)
            result[label + "_count"] = len(keys)
    else:
        require(task in SIMPLE, "Use the task-specific native reducer")
        if task in ("aslib", "movielens", "m4"):
            require(all(number(v) >= 0 for v in scores.values()), "Negative cost/error")
        value = mean(scores.values())
        result = {SIMPLE[task]: math.sqrt(value) if task == "movielens" else value}
    return validate(task, result)


def terminal_hits(target_rows, curves=None):
    """Project all 7,344 Dev cells to 24 terminal rates. Cross-check old curves if provided."""
    cells = {}
    for row in target_rows:
        d, f = int(row["dimension"]), int(row["function"])
        delta, hits = float(row["delta"]), int(row["hits"])
        require(
            row["part"] == "dev"
            and d in DIMS
            and 1 <= f <= 24
            and int(row["instances"]) == 4
            and 0 <= hits <= 4
            and math.isfinite(delta)
            and delta > 0,
            "Unexpected target row",
        )
        # COCO serializes e.g. 10.000000000000005 instead of 10.
        j = round((2 - math.log10(delta)) * 5)
        require(
            0 <= j <= 50 and math.isclose(delta, 10 ** (2 - j / 5), rel_tol=1e-12),
            "Target grid",
        )
        require((d, f, j) not in cells, "Repeated Dev cell")
        cells[d, f, j] = hits
    require(len(cells) == 6 * 24 * 51, "Incomplete COCO target grid")
    for d in DIMS:
        for f in range(1, 25):
            v = [cells[d, f, i] for i in range(51)]
            require(v == sorted(v, reverse=True), "Nonmonotonic target hits")
    totals = {
        (d, target): sum(cells[d, f, j] for f in range(1, 25))
        for d in DIMS
        for j, target in zip((5, 15, 30, 50), PRECISIONS, strict=True)
    }
    if curves is not None:
        checked = set()
        for c in curves:
            key = (c["dimension"], c["target"])
            require(
                key in totals and c["runs"] == 96 and key not in checked,
                "Unexpected curve",
            )
            last = 0
            for step, count in sorted(c["cumulative_hits"].items(), key=lambda item: int(item[0])):
                require(
                    str(int(step)) == str(step)
                    and 1 <= int(step) <= key[0] * 100
                    and type(count) is int
                    and last <= count <= 96,
                    "Malformed cumulative hits",
                )
                last = count
            require(last == totals[key], "Curve/target disagreement")
            checked.add(key)
        require(checked == set(totals), "Incomplete Dev curves")
    return validate("bbob", {bbob_key(*k): v / 96 for k, v in totals.items()})
