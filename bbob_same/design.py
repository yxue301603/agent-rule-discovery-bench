"""The single-function track consumes the published unit manifest, never the old pilot."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from itertools import product

from bbob_crossgroup.design import (
    CLIENTS,
    DIMS,
    IDS,
    REPEATS,
    ROOT,
    read_index,
    require,
)
from bbob_crossgroup.plan import table

from . import PROTOCOL

ARMS = ("H", "R", "P")
MANIFEST = ROOT / "BBOB_UNITS.csv"


@dataclass(frozen=True)
class Unit:
    function: int
    dimension: int

    def __post_init__(self):
        require(type(self.function) is int and 1 <= self.function <= 24, "Unknown function")
        require(type(self.dimension) is int and self.dimension in DIMS, "Unknown dimension")

    @property
    def key(self):
        return f"f{self.function:02d}/d{self.dimension}"

    @property
    def cap(self):
        return 100 * self.dimension

    def cases(self, part):
        return tuple(f"{self.key}/i{i}" for i in IDS[part])

    def functions(self, part):
        require(part in IDS, "Unknown part")
        return (self.function,)


@dataclass(frozen=True)
class Slot:
    unit: Unit
    client: str
    repeat: int

    @property
    def key(self):
        return f"{self.client}-r{self.repeat}-f{self.unit.function:02d}-d{self.unit.dimension:02d}"


UNITS = tuple(Unit(f, d) for f, d in product(range(1, 25), DIMS))
SLOTS = tuple(Slot(u, c, r) for c, r, u in product(CLIENTS, REPEATS, UNITS))
BY_SLOT = {s.key: s for s in SLOTS}


def verify():
    source = read_index()
    seen = set()
    with MANIFEST.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            u = Unit(int(row["function_id"]), int(row["dimension"]))
            require(
                u.key == row["unit"] and u.cap == int(row["limit_per_instance"]) and u not in seen,
                "Wrong or duplicate unit",
            )
            seen.add(u)
            for part, ids in IDS.items():
                require(
                    tuple(map(int, row[part + "_instances"].split())) == ids, "Different instances"
                )
                for case in u.cases(part):
                    require(source.pop(case)[:2] == (part, u.cap), "Wrong phase or budget")
    require(not source and seen == set(UNITS), "Incomplete BBOB roster")


def plan(out):
    from bbob_runner.store import write
    from bbob_runner.tasks import card, question

    verify()
    out.mkdir(parents=True, exist_ok=False)
    for stage, filename in (("prior", "before"), ("fit", "explore"), ("test", "solve")):
        for d in DIMS:
            write(
                out / "prompts" / f"d{d:02d}" / (filename + ".txt"),
                question("same", stage, d).encode(),
            )
        write(out / "tools" / (filename + ".txt"), card("same", stage).encode())
    table(
        out / "train.csv",
        (
            {
                "slot": s.key,
                "unit": s.unit.key,
                "cli": s.client,
                "repeat": s.repeat,
                "cap": s.unit.cap,
            }
            for s in SLOTS
        ),
    )
    table(
        out / "cases.csv",
        (
            {"unit": u.key, "phase": p, "case_id": c, "limit": u.cap}
            for u in UNITS
            for p in IDS
            for c in u.cases(p)
        ),
    )
    table(
        out / "test.csv",
        (
            {"pair_id": s.key + "/" + c, "slot": s.key, "case_id": c, "arm": a, "limit": s.unit.cap}
            for s in SLOTS
            for c in s.unit.cases("test")
            for a in ARMS
        ),
    )
    return {
        "protocol": PROTOCOL,
        "units": len(UNITS),
        "training_slots": len(SLOTS),
        "test_programs": len(SLOTS) * 3,
        "test_case_slots": len(SLOTS) * 15,
        "dev_request_limit": None,
        "execution_enabled": False,
    }
