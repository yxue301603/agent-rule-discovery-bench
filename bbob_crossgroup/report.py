"""Read-only analysis of committed Test receipts. Never imports or runs a solver."""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from . import design as cross
from .design import REPEATS, TARGET_COUNT, function_of, require
from .metrics import ert, grid
from .plan import table
from .records import check

CONTRASTS = (("M1", "M0"), ("M1", "A"), ("M0", "A"))
REPEAT_FIELDS = ("cli", "model", "dimension", "scope", "comparison")


def _csv(path, data):
    # Keep the JSONL as the source of truth. Never let a free-text note be a formula.
    def safe(x):
        if isinstance(x, str) and x.lstrip().startswith(("=", "-", "+", "@")):
            return "'" + x
        return x

    table(path, ({k: safe(v) for k, v in row.items()} for row in data))


def read(path, check=check):
    results, raw, models, sources, starts, tools, runs = {}, {}, {}, {}, {}, {}, set()
    with Path(path).open(encoding="utf-8-sig") as stream:
        for n, line in enumerate(stream, 1):
            if not line.strip():
                continue
            r = json.loads(line)
            item = check(r)
            slot, arm, case = r["slot"], r["arm"], r["case"]
            key = slot, arm, case
            require(key not in raw, f"Duplicate Test row at line {n}")
            runs.add(r["run"])
            require(
                models.setdefault(slot, r["model"]) == r["model"],
                "Different returned models in one slot",
            )
            if item is not None:
                src = (r["program"], r["method"])
                start = (r["opening"], r["seed"])
                require(
                    tools.setdefault(slot, r["environment"]) == r["environment"],
                    "Different public environments within a slot",
                )
                require(
                    sources.setdefault((slot, arm), src) == src,
                    "Program or inherited method changed between Test cases",
                )
                require(
                    starts.setdefault((slot, case), start) == start,
                    "Unpaired starting point or seed",
                )
                results[key] = item
            raw[key] = r
    require(len(runs) == 1, "Expected receipts from exactly one nonempty campaign")
    return next(iter(runs)), results, raw, models, sources


def _outcome(v):
    return "win" if v > 0 else "loss" if v < 0 else "tie"


def _compare(x, y):
    if x is None or y is None:
        return None, "unpaired"
    return 100 * (x.hits - y.hits) / TARGET_COUNT, _outcome(x.hits - y.hits)


def _unit(unit):
    return {"fold": unit.fold} if hasattr(unit, "fold") else {"function": unit.function}


def _case_rows(slots, raw, results, models, arms):
    for s in slots:
        for c in s.unit.cases("test"):
            for a in arms:
                key = s.key, a, c
                r, v = raw.get(key, {}), results.get(key)
                yield {
                    "slot": s.key,
                    "cli": s.client,
                    "model": models[s.key],
                    "repeat": s.repeat,
                    **_unit(s.unit),
                    "dimension": s.unit.dimension,
                    "case": c,
                    "arm": a,
                    "status": r.get("status", "unreported"),
                    "reason": r.get("reason", ""),
                    "program": r.get("program"),
                    "method": r.get("method"),
                    "limit": s.unit.cap,
                    "calls": v.calls if v else r.get("used_fe"),
                    "hits": v.hits if v else None,
                    "targets": TARGET_COUNT,
                    "score": v.hits / TARGET_COUNT if v else None,
                    **{f"first_{j:02d}": v.first[j] if v else None for j in range(TARGET_COUNT)},
                }


def _pairs(slots, results, models, sources, comparisons):
    for s in slots:
        for c in s.unit.cases("test"):
            for a, b in comparisons:
                x, y = (results.get((s.key, arm, c)) for arm in (a, b))
                delta, sign = _compare(x, y)
                same = None
                if x and y and (a, b) == comparisons[0]:
                    same = sources[s.key, a][1] == sources[s.key, b][1]
                yield {
                    "slot": s.key,
                    "cli": s.client,
                    "model": models[s.key],
                    "repeat": s.repeat,
                    **_unit(s.unit),
                    "dimension": s.unit.dimension,
                    "case": c,
                    "comparison": f"{a}-{b}",
                    "left_hits": x.hits if x else None,
                    "right_hits": y.hits if y else None,
                    "delta_pp": delta,
                    "result": sign,
                    "identical_method": same,
                }


def _panels(slots, models, roster):
    """Materialize all units even if only part of a dimension is present."""
    by_model = sorted({(s.client, models[s.key], s.repeat, s.unit.dimension) for s in slots})
    for cli, model, rep, dim in by_model:
        base = {"cli": cli, "model": model, "repeat": rep, "dimension": dim}
        members = [s for s in roster if (s.client, s.repeat, s.unit.dimension) == (cli, rep, dim)]
        all_cases = []
        for s in members:
            # A different model's slot cannot fill a gap here.
            slot = s.key if models.get(s.key) == model else None
            cases = [(slot, c) for c in s.unit.cases("test")]
            scope = f"G{s.unit.fold}" if hasattr(s.unit, "fold") else f"f{s.unit.function:02d}"
            yield {**base, "scope": scope}, cases
            all_cases.extend(cases)
        yield {**base, "scope": "all_24"}, all_cases


def _curve(base, arm, values):
    """The right-continuous ECDF is defined by all changes and both endpoints."""
    counts = Counter(q for x in values for q in x.first if q is not None)
    hit = 0
    total = TARGET_COUNT * len(values)
    for q in sorted(set(counts) | {0, 100 * base["dimension"]}):
        hit += counts[q]
        yield {
            **base,
            "arm": arm,
            "evaluations": q,
            "per_dimension": q / base["dimension"],
            "hit_count": hit,
            "target_count": total,
            "rate": hit / total,
        }


def _targets(slots, results, models, arms):
    for s in slots:
        for f in s.unit.functions("test"):
            cases = [c for c in s.unit.cases("test") if function_of(c) == f]
            for a in arms:
                xs = [results[s.key, a, c] for c in cases if (s.key, a, c) in results]
                for j, threshold in enumerate(grid()):
                    hit, cost, value = ert(xs, j) if len(xs) == len(cases) else (None, None, None)
                    yield {
                        "slot": s.key,
                        "cli": s.client,
                        "model": models[s.key],
                        "repeat": s.repeat,
                        "dimension": s.unit.dimension,
                        **_unit(s.unit),
                        "function": f,
                        "arm": a,
                        "j": j,
                        "target": threshold,
                        "valid": len(xs),
                        "expected": len(cases),
                        "success": hit,
                        "cost": cost,
                        "ert": value,
                    }


def _scores(panels, results, arms):
    for base, cases in panels:
        for arm in arms:
            xs = [results[s, arm, c] for s, c in cases if (s, arm, c) in results]
            total = len(cases) * TARGET_COUNT
            hits = sum(v.hits for v in xs) if len(xs) == len(cases) else None
            yield {
                **base,
                "arm": arm,
                "valid": len(xs),
                "expected": len(cases),
                "targets": total,
                "hits": hits,
                "score": hits / total if hits is not None else None,
            }


def _contrasts(panels, results, sources, comparisons):
    for base, cases in panels:
        for a, b in comparisons:
            pairs = [
                (s, results[s, a, c], results[s, b, c])
                for s, c in cases
                if (s, a, c) in results and (s, b, c) in results
            ]
            deltas = [x.hits - y.hits for _, x, y in pairs]
            counts = Counter(map(_outcome, deltas))
            complete = len(pairs) == len(cases)
            same = None
            if (a, b) == comparisons[0]:
                same = sum(sources[s, a][1] == sources[s, b][1] for s in {p[0] for p in pairs})
            yield {
                **base,
                "comparison": f"{a}-{b}",
                "paired": len(pairs),
                "expected": len(cases),
                "wins": counts["win"],
                "ties": counts["tie"],
                "losses": counts["loss"],
                "identical_method_slots": same,
                "delta_pp": 100 * sum(deltas) / (len(cases) * TARGET_COUNT) if complete else None,
            }


def _side_by_side(scores, contrasts, primary):
    """One row per actual model, dimension, held-out group and repeat."""
    keys = ("cli", "model", "dimension", "scope", "repeat")
    wide = {}
    for r in scores:
        k = tuple(r[x] for x in keys)
        dest = wide.setdefault(k, {**dict(zip(keys, k)), "expected": r["expected"]})
        dest[r["arm"]] = r["score"]
        dest[r["arm"] + "_valid"] = r["valid"]
    for r in contrasts:
        dest = wide[tuple(r[x] for x in keys)]
        code = r["comparison"].replace("-", "_minus_")
        dest[code + "_pp"] = r["delta_pp"]
        if r["comparison"] == primary:
            dest["primary_paired"] = r["paired"]
            dest["primary_wins"] = r["wins"]
            dest["primary_ties"] = r["ties"]
            dest["primary_losses"] = r["losses"]
            dest["identical_method_slots"] = r["identical_method_slots"]
    yield from wide.values()


def _repetitions(rows, label, metric):
    groups = defaultdict(dict)
    keys = (*REPEAT_FIELDS[:-1], label)
    for r in rows:
        groups[tuple(r[k] for k in keys)][r["repeat"]] = r[metric]
    for k, by_rep in groups.items():
        values = [by_rep.get(n) for n in REPEATS]
        complete = all(v is not None for v in values)
        stats = {
            "valid_repeats": sum(v is not None for v in values),
            "mean": statistics.fmean(values) if complete else None,
            "min": min(values) if complete else None,
            "max": max(values) if complete else None,
        }
        if metric == "delta_pp":
            for name in ("win", "tie", "loss"):
                stats[f"repeats_{name}"] = (
                    sum(_outcome(v) == name for v in values) if complete else None
                )
        yield {
            **dict(zip(keys, k)),
            "metric": metric,
            **{f"repeat_{n}": by_rep.get(n) for n in REPEATS},
            **stats,
        }


def make(path, destination, *, design=cross, checker=check, comparisons=CONTRASTS):
    arms = design.ARMS
    run, values, raw, models, sources = read(path, checker)
    slots = [s for s in design.SLOTS if s.key in models]
    panels = list(_panels(slots, models, design.SLOTS))
    scores = list(_scores(panels, values, arms))
    contrasts = list(_contrasts(panels, values, sources, comparisons))
    out = Path(destination)
    out.mkdir(parents=True, exist_ok=False)
    _csv(
        out / "coverage.csv",
        (
            {
                "slot": s.key,
                "cli": s.client,
                "model": models.get(s.key),
                "repeat": s.repeat,
                "unit": s.unit.key,
                "arm": a,
                "expected": len(s.unit.cases("test")),
                "scored": sum((s.key, a, c) in values for c in s.unit.cases("test")),
                "missing": sum(
                    raw.get((s.key, a, c), {}).get("status") == "missing"
                    for c in s.unit.cases("test")
                ),
                "unreported": sum((s.key, a, c) not in raw for c in s.unit.cases("test")),
            }
            for s in design.SLOTS
            for a in arms
        ),
    )
    _csv(out / "cases.csv", _case_rows(slots, raw, values, models, arms))
    _csv(out / "pairs.csv", _pairs(slots, values, models, sources, comparisons))
    _csv(out / "side_by_side.csv", _side_by_side(scores, contrasts, "-".join(comparisons[0])))
    _csv(out / "scores.csv", scores)
    _csv(out / "contrasts.csv", contrasts)
    _csv(out / "score_repeats.csv", _repetitions(scores, "arm", "score"))
    _csv(out / "contrast_repeats.csv", _repetitions(contrasts, "comparison", "delta_pp"))
    _csv(out / "ert.csv", _targets(slots, values, models, arms))

    def curves():
        for base, cases in panels:
            for a in arms:
                rows = [values[s, a, c] for s, c in cases if (s, a, c) in values]
                if len(rows) == len(cases):
                    yield from _curve(base, a, rows)

    if any(row["valid"] == row["expected"] for row in scores):
        _csv(out / "ecdf.csv", curves())
    summary = {
        "protocol": design.PROTOCOL,
        "run": run,
        "slots_seen": len(slots),
        "slots_planned": len(design.SLOTS),
        "expected_full_rows": sum(len(s.unit.cases("test")) * len(arms) for s in design.SLOTS),
        "rows_received": len(raw),
        "rows_scored": len(values),
        "ecdf_complete_panels_only": True,
        "interpretation": "No causal or discovery verdict is computed from scores.",
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
