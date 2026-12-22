"""Pair native scores without mixing tasks, system versions, targets or repeats."""

from collections import Counter, defaultdict
from statistics import fmean

from transfer_review.checks.common import require
from transfer_review.review import CLIENTS, REPEATS, TASKS, text

from .feedback import number
from .plan import VIEWS

CONTRASTS = (("H", "P"), ("H", "A"), ("R", "A"), ("P", "A"))


def ert(task, observations):
    """Triples (first hit or None, actual evaluations, cap) for ONE target."""
    require(task in ("bbob", "pbo"), "ERT task")
    cost = hits = n = 0
    for first, used, cap in observations:
        n += 1
        require(type(used) is int and type(cap) is int and 0 < used <= cap, "Invalid call count")
        if first is None:
            cost += cap if task == "pbo" else used
        else:
            require(type(first) is int and 1 <= first <= used, "Invalid first hit")
            hits += 1
            cost += first
    require(n, "Empty ERT denominator")
    return {"value": cost / hits if hits else "inf", "hits": hits, "runs": n, "cost": cost}


def terminal_ecdf(hits):
    """COCO Test ECDF endpoint for ONE dimension from archived hit counts only."""
    require(len(hits) == 24 and all(len(row) == 51 for row in hits), "Expected functions x targets")
    require(all(type(v) is int and 0 <= v <= 5 for row in hits for v in row), "Hits out of range")
    require(all(sorted(row, reverse=True) == list(row) for row in hits), "Target nesting")
    return sum(sum(row) for row in hits) / (24 * 5 * 51)


# Conventional native field names. Additional descriptive diagnostics must
# still state a direction. They are never automatically combined across tasks.
LOWER = frozenset(
    [
        "rmse",
        "smape",
        "mase",
        "owa",
        "par10",
        "mean_par10",
        "ert",
        "regret",
        "terminal_regret",
        "hpwl",
        "best_hpwl",
        "final_hpwl",
        "tdis_tot",
        "idis_tot",
        "ener_tot",
        "cost_tot",
        "emis_tot",
        "pele_tot",
        "pgas_tot",
        "pdih_tot",
        "time_rat",
    ]
)
HIGHER = frozenset(
    [
        "composite",
        "composite_score",
        "anytime_score",
        "final_score",
        "return",
        "mean_return",
        "hit_rate",
        "hits",
        "ecdf",
        "terminal_ecdf",
        "standard",
        "reward_low_fp_rate",
        "reward_low_fn_rate",
        "best_external",
        "best_internal",
        "n64_hit",
        "n625_hit",
    ]
)


def difference(left, right, *, direction, metric):
    """Positive is improvement. Infinity denotes no successes and is never subtracted."""
    require(text(metric) and direction in ("higher", "lower"), "Metric direction required")
    metric = metric.strip().casefold()
    if metric in HIGHER or metric in LOWER:
        require(
            direction == ("higher" if metric in HIGHER else "lower"),
            "Reversed native metric direction",
        )
    for value in (left, right):
        if value == "inf":
            require(metric == "ert" and direction == "lower", "Only ERT can be infinite")
        elif value is not None:
            number(value)
    if left is None or right is None:
        return {"delta": None, "status": "missing"}
    if "inf" in (left, right):
        status = (
            "neither_hit" if left == right else "only_right_hit" if left == "inf" else "only_left_hit"
        )
        return {"delta": None, "status": status}
    return {
        "delta": number(left - right if direction == "higher" else right - left),
        "status": "finite",
    }


def pair(records):
    """One reviewed unit/metric per input record, including failed slots.

    'unit' distinguishes native strata, e.g. dimension, function-target, KPI
    and building. 'panel' names the *same* set of native starts and budgets for
    this paired unit. 'inputs' are per-view material fingerprints (no roles).
    """
    tables = defaultdict(dict)
    for row in records:
        task, client, model, repeat = (row[k] for k in ("task", "client", "model", "repeat"))
        require(
            task in TASKS
            and client in CLIENTS
            and text(model)
            and type(repeat) is int
            and repeat in REPEATS,
            "Unknown system or repeat",
        )
        require(
            all(text(row[k]) for k in ("unit", "metric", "direction")),
            "Name native unit and metric",
        )
        group = (task, client, model, row["unit"], row["metric"])
        require(repeat not in tables[group], "Repeated unit")
        values = row["scores"]
        require(
            set(values) == set(VIEWS)
            and set(row["inputs"]) == set(VIEWS)
            and set(row["panels"]) == set(VIEWS),
            "Four slots required",
        )
        reasons = row["missing"]
        require(
            set(reasons) == {k for k, v in values.items() if v is None}
            and all(text(x) for x in reasons.values()),
            "Account for missing slots",
        )
        valid = set(VIEWS) - set(reasons)
        if "frozen_ids" in row:
            frozen = row["frozen_ids"]
            require(
                set(frozen) == set(VIEWS)
                and all(text(frozen[k]) and row["inputs"][k] not in frozen.values() for k in valid),
                "Handoff fingerprints and program identifiers must be separate",
            )
        require(
            all(text(row["inputs"][k]) and text(row["panels"][k]) for k in valid),
            "Missing input or panel ID",
        )
        diffs = {}
        for l, r in CONTRASTS:
            val = difference(values[l], values[r], direction=row["direction"], metric=row["metric"])
            if {l, r} <= valid:
                val["same_materials"] = row["inputs"][l] == row["inputs"][r]
                if row["panels"][l] != row["panels"][r]:
                    val.update(delta=None, status="different_panel")
            diffs[l + "-" + r] = val
        tables[group][repeat] = {**row, "comparisons": diffs}
    require(tables, "No planned units supplied")
    output = []
    for (task, client, model, unit, metric), reps in sorted(tables.items()):
        require(set(reps) == set(REPEATS), "Include all three repeat records, even if missing")
        require(len({r["direction"] for r in reps.values()}) == 1, "Changed direction")
        report = {}
        for l, r in CONTRASTS:
            label = l + "-" + r
            rows = [reps[i]["comparisons"][label] for i in REPEATS]
            finite = [x["delta"] for x in rows if x["status"] == "finite"]
            distinct = [x["delta"] for x in rows if x["status"] == "finite" and not x["same_materials"]]
            report[label] = {
                "finite": summarize(finite),
                "different_materials_only": summarize(distinct),
                "status": dict(Counter(x["status"] for x in rows)),
            }
        output.append(
            {
                "task": task,
                "client": client,
                "model": model,
                "unit": unit,
                "metric": metric,
                "repeats": [reps[i] for i in REPEATS],
                "summary": report,
            }
        )
    return output


def summarize(values):
    return {
        "count": len(values),
        "mean": fmean(values) if values else None,
        "range": [min(values), max(values)] if values else None,
        "positive": sum(v > 0 for v in values),
        "zero": values.count(0),
        "negative": sum(v < 0 for v in values),
    }


def leave_one_out(groups, reducer):
    """Recompute a native aggregate on whole objects. No pseudo-replication."""
    require(len(groups) > 1, "Need at least two objects")
    return {name: reducer({k: v for k, v in groups.items() if k != name}) for name in groups}
