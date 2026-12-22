"""Recompute the final v2 roster and caps from the frozen public assignment.

Host data only. There are no API endpoints, model IDs, random orders, costs,
or authorizations in this plan. The values are maxima or workload sizes.
"""

import collections
import csv
import json
from functools import cache
from types import MappingProxyType

from transfer_review.checks.common import index, require
from transfer_review.review import CLIENTS, FOLDS, REPEATS, TASKS, sha

from .handoff import BOUNDARIES
from .prompts import KEYS, prompts

SPLITS = ("fit", "dev", "test")
VIEWS = ("A", "P", "R", "H")
DEV_MAX = 2
INTERACTIVE = frozenset(("macro", "bbob", "pbo", "alchemy", "boptest", "nab"))
# Tight caps previously audited on the original starts. Do not open Test data to plan.
HPOB_DEV = 39_051
HPOB_TEST = 39_139


@cache
def limits(task, part):
    """Per-start limits are not transferable. Missing tables have no query interface."""
    require(
        task in INTERACTIVE and part in ("fit", "dev"),
        "Expected an interactive training split",
    )
    values = {r["case_id"]: int(r["native_or_project_limit"]) for r in index(task) if r["part"] == part}
    return MappingProxyType(values)


def index_stats(code, size):
    cases, operations, groups = (
        collections.Counter(),
        collections.Counter(),
        collections.defaultdict(set),
    )
    seen = set()
    for row in index(code):
        key = row.get("case_id") or row["series_id"]
        require(key not in seen, "重复主键 " + code)
        seen.add(key)
        if code == "m4":
            last = 0
            for part in SPLITS:
                first, end = int(row[part + "_first"]), int(row[part + "_last"])
                require(first == last + 1 and end >= first, "M4 非连续区间")
                if part != "fit":
                    require(end - first + 1 == int(row["horizon"]), "M4 窗口")
                last = end
                cases[part] += 1
                operations[part] += end - first + 1
                groups[part].add(key)
            continue
        if code in {"movielens", "aslib"}:
            part = row["outer1"]
            f = int(row["original_fold"])
            d = {2} if code == "movielens" else {2, 3, 4}
            require(part == ("test" if f == 1 else ("dev" if f in d else "fit")), "外折")
            amount = 1
        else:
            part = row["part"]
            amount = int(row["native_or_project_limit"] or 0)
        require(part in SPLITS, "划分")
        if code == "pbo":
            n = int(key.split("/")[1][1:])
            require(amount == (5 if n == 625 else 100) * n**2, "PBO 预算")
        if code == "bbob":
            require(amount == 100 * int(key.split("/")[1][1:]), "BBOB 预算")
        if code in {"macro", "alchemy", "boptest"}:
            require(amount == (14 if code == "boptest" else 200), "单项长度")
        cases[part] += 1
        operations[part] += amount
        groups[part].add(row.get("group", key))
    for part in SPLITS:
        require(cases[part] == int(size[part]), code + " 实例数")
        if size[part + "_operations"]:
            require(operations[part] == int(size[part + "_operations"]), code + " 工作量")
    if code != "m4":
        require(
            sum(len(x) for x in groups.values()) == len(set.union(*groups.values())),
            code + " 自然分组跨集合",
        )
    return {
        "indexed_cases": [cases[k] for k in SPLITS],
        "groups": [len(groups[k]) for k in SPLITS],
        "operations": [operations[k] for k in SPLITS],
    }


def roster():
    for task in KEYS:
        for client in CLIENTS:
            for r in REPEATS:
                yield {
                    "task": task,
                    "outer": 1 if task in FOLDS else None,
                    "client": client,
                    "repeat": r,
                    "model": None,
                    "status": "review_only",
                }


def plan():
    n = len(CLIENTS) * len(REPEATS)
    programs = n * len(VIEWS)
    sizes = {r["benchmark"]: r for r in index("sizes") if r["outer"] == "1"}
    require(set(KEYS) == set(sizes) == set(TASKS) == set(BOUNDARIES), "Task list drift")
    work = {}
    for task in KEYS:
        panel = index_stats(task, sizes[task])
        fit, dev, test = panel["operations"]
        if task == "hpob":
            require(
                panel["indexed_cases"] == [758, 91, 430] and test == 43000,
                "HPO-B nominal",
            )
            fit, dev, test = 758, HPOB_DEV, HPOB_TEST
        require(min(fit, dev, test) > 0, "Incomplete budget")
        work[task] = {
            "native_index": panel,
            "fit_once": fit,
            "dev_once": dev,
            "test_each": test,
            "fit_all": n * fit,
            "dev_all_max": n * DEV_MAX * dev,
            "calibration_all": programs * dev if task == "nab" else 0,
            "test_all": programs * test,
        }
    count = len(tuple(roster()))
    require(count == 90, "Unexpected paired unit count")
    return {
        "status": "review_only",
        "views": VIEWS,
        "primary": ["H", "P"],
        "confirmed_design": {
            "protocol": "v2",
            "finalized_on": "2026-12-22",
            "tasks": KEYS,
            "clients": CLIENTS,
            "repeats_per_client": len(REPEATS),
            "test_folds": {"aslib": 1, "movielens": "u1"},
            "fit": {
                "trainers_per_unit": 1,
                "serial": True,
                "budgets_per_interactive_start": 1,
                "allow_reread": True,
                "transfer_unused_queries": False,
            },
            "dev": {
                "minimum": 0,
                "maximum_per_training": DEV_MAX,
                "complete_split": True,
                "charge_on_acceptance": True,
                "feedback": "task_aggregates_and_status_only",
                "selection": "trainer_nominates_one_registered_checked_version",
            },
            "test": {
                "programs_per_view": 1,
                "freeze_before_test": True,
                "pair_starts_before_ordering": True,
                "online_model_calls": False,
                "nab_dev_calibrations_per_program": 1,
                "pbo_unresolved_version_or_scale": "defer_entire_task",
                "boptest": "same_version_per_building_per_kpi",
            },
            "views": VIEWS,
            "primary": ["H", "P"],
            "handoff": {task: BOUNDARIES[task].kind for task in KEYS},
        },
        "units": count,
        "max_dev_submissions": count * DEV_MAX,
        "max_test_programs": count * len(VIEWS),
        "model_calls": 0,
        "test_evaluations": 0,
        "workloads": work,
    }


def prepare(cache, out=None):
    review = plan()
    texts = prompts(cache)
    review["texts"] = len(texts)
    review["native_macro_included"] = cache is not None
    if out is not None:
        require(
            len(texts) == 50,
            "A complete export requires the upstream public macro fields",
        )
        out.mkdir(parents=True, exist_ok=False)
        for key, raw in texts.items():
            file = out / "host-prompts" / (key + ".txt")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(raw)
            require(sha(file.read_bytes()) == sha(raw), "Round trip mismatch")
        with (out / "units.csv").open("x", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(next(roster())))
            writer.writeheader()
            writer.writerows(roster())
        from .forms import write_tables

        write_tables(out / "host-tables", review)
        (out / "plan.json").write_text(
            json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return review
