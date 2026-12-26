"""Private schedule. Never pass these rows or their identifiers to participants."""

from __future__ import annotations

import csv
import itertools
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from . import PROTOCOL

DIMS = (2, 3, 5, 10, 20, 40)
GROUPS = MappingProxyType(
    {
        1: (1, 2, 3, 4, 5),
        2: (6, 7, 8, 9),
        3: (10, 11, 12, 13, 14),
        4: (15, 16, 17, 18, 19),
        5: (20, 21, 22, 23, 24),
    }
)
IDS = MappingProxyType(
    {
        "fit": (1, 2, 3, 101, 102, 103),
        "dev": (4, 5, 104, 105),
        "test": (106, 107, 108, 109, 110),
    }
)
ARMS = ("A", "M0", "M1")
CLIENTS = ("claude", "codex", "dsh")
REPEATS = (1, 2, 3)
DEV_TARGETS = (("10", 5), ("0.1", 15), ("0.0001", 30), ("1e-8", 50))
TARGET_COUNT = 51
ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "transfer" / "index" / "bbob.csv"


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Unit:
    fold: int
    dimension: int

    def __post_init__(self):
        require(type(self.fold) is int and self.fold in GROUPS, "Invalid held-out group")
        require(type(self.dimension) is int and self.dimension in DIMS, "Invalid dimension")

    @property
    def key(self):
        return f"k{self.fold}-d{self.dimension:02d}"

    @property
    def cap(self):
        return self.dimension * 100

    def groups(self, phase):
        test = self.fold
        dev = self.fold % len(GROUPS) + 1
        require(phase in IDS, "Unknown phase")
        if phase == "test":
            return (test,)
        if phase == "dev":
            return (dev,)
        return tuple(g for g in GROUPS if g not in (dev, test))

    def functions(self, phase):
        return tuple(f for g in self.groups(phase) for f in GROUPS[g])

    def cases(self, phase):
        return tuple(
            f"f{f:02d}/d{self.dimension}/i{i}" for f in self.functions(phase) for i in IDS[phase]
        )

    def stage(self, case):
        for phase in IDS:
            if case in self.cases(phase):
                return phase
        raise ValueError("Case outside this fold, dimension or instance set")


UNITS = tuple(Unit(k, d) for k, d in itertools.product(GROUPS, DIMS))


@dataclass(frozen=True)
class Slot:
    unit: Unit
    client: str
    repeat: int

    def __post_init__(self):
        require(type(self.unit) is Unit and self.client in CLIENTS, "Unregistered slot")
        require(type(self.repeat) is int and self.repeat in REPEATS, "Invalid repetition")

    @property
    def key(self):
        return f"{self.client}-r{self.repeat}-{self.unit.key}"


SLOTS = tuple(Slot(u, c, r) for c, r, u in itertools.product(CLIENTS, REPEATS, UNITS))
BY_SLOT = MappingProxyType({s.key: s for s in SLOTS})


def function_of(case):
    match = re.fullmatch(r"f([0-9]{2})/d[0-9]+/i[0-9]+", case)
    require(match is not None, "Malformed case key")
    return int(match[1])


def read_index(path=INDEX):
    """Match all original project IDs, instance partitions and per-case limits."""
    expected = {
        f"f{f:02d}/d{d}/i{i}": (phase, 100 * d, f"i{i}")
        for phase, instances in IDS.items()
        for i in instances
        for f in range(1, 25)
        for d in DIMS
    }
    source = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            case = row["case_id"]
            value = (row["part"], int(row["native_or_project_limit"]), row["group"])
            require(
                case not in source and expected.get(case) == value,
                "Modified or duplicate source row: " + case,
            )
            source[case] = value
    require(len(source) == 2160 and expected == source, "Incomplete source index")
    return source


def plans():
    """No test assets, models, objective calls or hidden feedback."""
    for u in UNITS:
        row = {"unit": u.key, "fold": u.fold, "dimension": u.dimension, "limit": u.cap}
        for phase in IDS:
            count = len(u.cases(phase))
            row.update(
                {
                    phase + "_groups": " ".join(f"G{g}" for g in u.groups(phase)),
                    phase + "_functions": " ".join(f"f{f:02d}" for f in u.functions(phase)),
                    phase + "_ids": " ".join(map(str, IDS[phase])),
                    phase + "_cases": count,
                    phase + "_fe": count * u.cap,
                }
            )
        yield row


def assignments():
    for u in UNITS:
        for p in IDS:
            for g in u.groups(p):
                for f in GROUPS[g]:
                    for i in IDS[p]:
                        yield {
                            "unit": u.key,
                            "fold": u.fold,
                            "dimension": u.dimension,
                            "phase": p,
                            "group": f"G{g}",
                            "function": f,
                            "instance": i,
                            "case_id": f"f{f:02d}/d{u.dimension}/i{i}",
                            "limit": u.cap,
                        }


def test_slots():
    for slot in SLOTS:
        for case in slot.unit.cases("test"):
            pair = f"{slot.key}/{case}"
            for arm in ARMS:
                yield {
                    "pair_id": pair,
                    "slot": slot.key,
                    "unit": slot.unit.key,
                    "cli": slot.client,
                    "repeat": slot.repeat,
                    "arm": arm,
                    "case_id": case,
                    "limit": slot.unit.cap,
                }


def inventory(index=INDEX):
    from collections import Counter

    original = read_index(index)
    rows = list(assignments())
    seen = Counter(r["case_id"] for r in rows)
    require(len({(r["unit"], r["case_id"]) for r in rows}) == len(rows), "Duplicate assignment")
    require(set(seen) == set(original), "Plan does not cover the index")
    for u in UNITS:
        f = [n for p in IDS for n in u.functions(p)]
        require(len(f) == 24 and set(f) == set(range(1, 25)), "Groups overlap")
        require(u.groups("test") == (u.fold,), "Wrong Test group")
    for r in rows:
        p, cap, instance = original[r["case_id"]]
        require(
            (p, cap, instance) == (r["phase"], r["limit"], f"i{r['instance']}"),
            "Phase or budget differs from original",
        )
        require(seen[r["case_id"]] == (3 if p == "fit" else 1), "Wrong fold multiplicity")
    phases = {}
    for p in IDS:
        subset = [r for r in rows if r["phase"] == p]
        phases[p] = {
            "unique": len({r["case_id"] for r in subset}),
            "uses": len(subset),
            "max_fe": sum(r["limit"] for r in subset),
        }
    copies = len(CLIENTS) * len(REPEATS)
    fit_ceiling = phases["fit"]["max_fe"] * copies
    test_ceiling = phases["test"]["max_fe"] * copies * len(ARMS)
    return {
        "protocol": PROTOCOL,
        "source_ids": len(original),
        "units": len(UNITS),
        "training_slots": len(SLOTS),
        "per_cli_repeat": phases,
        "test_programs": len(SLOTS) * len(ARMS),
        "test_case_slots": sum(len(s.unit.cases("test")) * len(ARMS) for s in SLOTS),
        "three_way_pairs": phases["test"]["uses"] * copies,
        "client_labels": CLIENTS,
        "repeats": REPEATS,
        "full_schedule_fe": {
            "fit_ceiling": fit_ceiling,
            "test_all_arms_ceiling": test_ceiling,
            "outside_dev_ceiling": fit_ceiling + test_ceiling,
            "dev_optional_single_round_scale": phases["dev"]["max_fe"] * copies,
            "including_dev_ceiling": None,
        },
        "dev_request_limit": None,
        "dev_counts": "one complete application per unit for scale only",
        "test_counts": "one arm for per_cli_repeat",
        "execution_enabled": False,
    }
