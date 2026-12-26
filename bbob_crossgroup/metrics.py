"""Host-only projections of original COCO observer records. No solver imports."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from pathlib import Path
import json
import math

from .design import DEV_TARGETS, TARGET_COUNT, require


@cache
def grid():
    """Use the release grid verbatim, including COCO's floating-point rounding."""
    raw = Path(__file__).with_name("coco-grid.json").read_bytes()
    require(
        sha256(raw).hexdigest()
        == "a0c709e9ffd629858bdaa6e0f6439ffec42866e6d8992fee51c268aa16c0cb58",
        "Expected the archived COCO precision grid",
    )
    values = tuple(json.loads(raw))
    require(
        len(values) == TARGET_COUNT
        and all(math.isclose(v, 10 ** (2 - j / 5), rel_tol=1e-12) for j, v in enumerate(values)),
        "Bad target grid",
    )
    return values


@dataclass(frozen=True)
class Result:
    case: str
    calls: int
    first: tuple[int | None, ...]

    @property
    def hits(self):
        return sum(q is not None for q in self.first)


def reduce_case(unit, part, row):
    """The host provides crossings from the noise-free .dat, never best y itself."""
    require(
        part in ("dev", "test") and row.get("part") == part and row["case"] in unit.cases(part),
        "Wrong case/phase",
    )
    m = row["metrics"]
    calls = m["calls"]
    require(
        type(calls) is int and type(m["limit"]) is int and 0 < calls <= m["limit"] == unit.cap,
        "Evaluation counter mismatch",
    )
    first = [None] * TARGET_COUNT
    previous = 0
    best = math.inf
    n = 0
    for q, gap in m["crossings"]:
        require(
            type(q) is int and max(previous, 1) <= q <= calls and (previous or q == 1),
            "Invalid observer time",
        )
        require(
            type(gap) in (int, float) and math.isfinite(gap) and gap <= best,
            "Expected ordered best noise-free gaps",
        )
        previous, best = q, gap
        while n < TARGET_COUNT and gap <= grid()[n]:
            first[n] = q
            n += 1
    require(previous > 0, "Missing observer data")
    if "first_hit" in m:
        # final_target_hit in the native runtime refers to 1e-8, even though
        # the last serialized target is a few ulps above that number.
        ref = next((q for q, gap in m["crossings"] if gap <= 1e-8), None)
        require(m["first_hit"] == ref, "Native final target status differs")
    return Result(row["case"], calls, tuple(first))


def dev_feedback(unit, rows):
    """Only these four values and the outcome are visible to the trainer."""
    rows = tuple(rows)
    members = unit.cases("dev")
    require(
        len(rows) == len(members) and {r["case"] for r in rows} == set(members),
        "Dev needs one complete panel",
    )
    require(
        all(r.get("status", "scored") == "scored" for r in rows), "Do not score an incomplete Dev"
    )
    expected_programs = {r["program"] for r in rows}
    require(len(expected_programs) == 1 and all(expected_programs), "One Dev program per request")
    values = [reduce_case(unit, "dev", r) for r in rows]
    return {
        "status": "complete",
        "rates": {
            label: sum(v.first[j] is not None for v in values) / len(members)
            for label, j in DEV_TARGETS
        },
    }


def ert(values, target):
    """One f, D, arm and repetition. Non-hits contribute actual calls."""
    require(
        len(values) == 5
        and len({v.case.rsplit("/", 1)[0] for v in values}) == 1
        and len({v.case for v in values}) == 5,
        "Incomplete function panel",
    )
    hits = sum(v.first[target] is not None for v in values)
    cost = sum(v.calls if v.first[target] is None else v.first[target] for v in values)
    return hits, cost, cost / hits if hits else "inf"
