"""Bind trusted native evaluators to host-only assignment and budget checks.

The evaluator supplies the native aggregation itself, e.g. COCO ECDF/ERT,
not an unweighted mean invented by this host. Never expose a Case to a model.
"""
from dataclasses import dataclass

from .build import must, reader
from .protocol import ROOT, TRIPLES, budget, memberships
from .workflow import metrics


@dataclass(frozen=True)
class Case:
    name: str
    limit: int | None


def cases(key, stage):
    must(stage in ("fit", "dev", "test"), "Unknown stage")
    name = key.benchmark
    if name in TRIPLES:
        for row in reader(ROOT / (name + ".csv")):
            if row["part"] == stage:
                yield Case(row["case_id"], int(row["native_or_project_limit"] or 0) or None)
    else:
        for case, part in memberships(name, key.outer):
            if part == stage:
                yield Case(case, None)


class Native:
    """An adapter for reviewed scorers. Check counts, caps and matched keys.

    A scorer receives (key, stage, cases, source, calibration), performs only
    that stage, and returns (aggregate, records). Each record is a dictionary
    with case, used, scores and optional trace. All IDs/traces remain host-side.
    Per-case scores must be safe for release, not arbitrary raw predictions.
    """
    def __init__(self, scorer, score_names):
        self.scorer = scorer
        self.names = frozenset(score_names)
        must(self.names, "Declare the native metrics")

    def run(self, key, stage, source, calibration):
        inventory = tuple(cases(key, stage))
        aggregate, records = self.scorer(key, stage, inventory, source, calibration)
        aggregate = metrics(aggregate)
        must(aggregate.keys() <= self.names, "Undeclared metric")
        rows, total = [], 0
        for case, row in zip(inventory, records, strict=True):
            must(row["case"] == case.name, "Wrong stage, missing or reordered case")
            if case.limit is not None:
                total += budget(key.benchmark, case.limit, row["used"], "complete")
            else:
                must(row.get("used") is None, "Unexpected query count")
            if row.get("scores"):
                must(metrics(row["scores"]).keys() <= self.names, "Undeclared case metric")
            rows.append(row)
        return aggregate, rows, total

    def dev(self, key, source):
        overall, rows, total = self.run(key, "dev", source, None)
        # Do not return IDs, raw observations, labels or traces. Avoid individual
        # errors when those could reveal a hidden target (e.g. MovieLens).
        individual = [] if key.benchmark in ("movielens", "m4") else [
            row["scores"] for row in rows if row.get("scores")]
        return overall, individual, {"units": len(rows), "operations": total}

    def test(self, key, source, calibration):
        overall, rows, total = self.run(key, "test", source, calibration)
        return overall, {"records": rows, "operations": total}
