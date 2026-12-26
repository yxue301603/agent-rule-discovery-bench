"""Produce non-executable planning files from the approved project index."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .design import (
    ARMS,
    DEV_TARGETS,
    DIMS,
    GROUPS,
    IDS,
    INDEX,
    PROTOCOL,
    SLOTS,
    Unit,
    assignments,
    inventory,
    plans,
    test_slots,
)
from .prompts import fit, prior, solve


def csv_file(path, fields, rows):
    with Path(path).open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def table(path, rows):
    it = iter(rows)
    first = next(it)
    from itertools import chain

    csv_file(path, list(first), chain([first], it))


def make(out, index=INDEX):
    from bbob_runner.tasks import card

    stats = inventory(index)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    (out / "tools").mkdir()
    for stage, label in (("prior", "before"), ("fit", "explore"), ("test", "solve")):
        (out / "tools" / f"{label}.txt").write_text(card("cross", stage), encoding="utf-8")
    table(out / "units.csv", plans())
    table(out / "cases.csv", assignments())
    table(
        out / "train.csv",
        (
            {
                "slot": s.key,
                "unit": s.unit.key,
                "cli": s.client,
                "repeat": s.repeat,
                "actual_model": "",
                "m0_receipt": "",
                "m1_receipt": "",
                "dev_requests": "",
                "fit_fe": "",
                "dev_fe": "",
                "training_status": "",
            }
            for s in SLOTS
        ),
    )
    table(out / "test.csv", test_slots())
    rows = []
    for k in GROUPS:
        u = Unit(k, DIMS[0])
        row = {"fold": k}
        for p in IDS:
            row.update(
                {
                    p + "_groups": " ".join(f"G{g}" for g in u.groups(p)),
                    p + "_functions": " ".join(f"f{f:02d}" for f in u.functions(p)),
                    p + "_per_dimension": len(u.cases(p)),
                }
            )
        rows.append(row)
    table(out / "folds.csv", rows)
    # A reused index alone says nothing about any given model's prior exposure.
    table(
        out / "exposure.csv",
        (
            {
                "unit": u.key,
                "case_id": c,
                "source": "original_suite_reuse",
                "prior_access": "unassessed",
                "independence": "within_current_training_only",
            }
            for k in GROUPS
            for d in DIMS
            for u in (Unit(k, d),)
            for c in u.cases("test")
        ),
    )
    # These blank host-side forms never constrain a trainer's method format.
    fields = {
        "dev_log": "slot model request version outcome hit_10 hit_0.1 hit_1e-4 hit_1e-8 used_fe model_requests seconds paid_cny pending_cny notes",
        "review": "slot model version artifact origin observed_before change evidence dependencies duplicates review_status notes",
        "behavior": "slot model arm case_id evaluation previous_observations prediction predicted_before feedback counterexample called decision_changed evidence",
        "usage": "slot model phase arm dev_request case_id fe model_requests input_uncached cache_read cache_write output_tokens elapsed_seconds paid_cny unsettled_cny outcome",
        "test_programs": "slot model arm inherited_package selected_receipt prompt toolchain program frozen_utc outcome",
        "training_events": "slot model event_id phase kind artifact_ref feedback_ref chronology notes",
        "failures": "slot model phase arm case_id request version outcome cause used_fe billed_cny pending_cny disposition",
    }
    for fname, keys in fields.items():
        csv_file(out / f"{fname}.csv", keys.split(), [])
    config = {
        "version": PROTOCOL,
        "benchmark": "bbob",
        "year": 2023,
        "clients": stats["client_labels"],
        "repeats": stats["repeats"],
        "fold_rule": "test = k, dev = k % 5 + 1, fit = complementary 3 groups",
        "split_unit": "fold x fixed dimension",
        "dev_feedback": "four whole-panel rates only",
        "track": "cross_group",
        "arms": ARMS,
        "primary": ["M1", "M0"],
        "secondary": [["M1", "A"], ["M0", "A"]],
        "groups": dict(GROUPS),
        "dimensions": DIMS,
        "instances": dict(IDS),
        "dev_target_index": dict(DEV_TARGETS),
        "query_limit": "100 * dimension",
        "dev_request_limit": None,
        "test_target_grid": "10 ** (2 - j/5), j=0..50, serialized COCO thresholds",
        "test_reporting": "per CLI, actual model and D. All 24 functions receive equal weight",
        "project_history": "reused original suite, not a newly drawn test",
        "funding": None,
        "model_routes": None,
        "execution_enabled": False,
    }
    from .metrics import grid

    table(
        out / "targets.csv",
        (
            {
                "target_index": j,
                "threshold": delta,
                "dev_label": next((n for n, i in DEV_TARGETS if i == j), ""),
            }
            for j, delta in enumerate(grid())
        ),
    )
    for name, obj in (("design", config), ("summary", stats)):
        (out / f"{name}.json").write_text(
            json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    for d in DIMS:
        folder = out / "prompts" / f"d{d:02d}"
        folder.mkdir(parents=True)
        for label, fn in (("before", prior), ("explore", fit), ("solve", solve)):
            (folder / f"{label}.txt").write_text(fn(d), encoding="utf-8")
    return stats
