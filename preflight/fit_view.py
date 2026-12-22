"""Prepare a proposed read-only view of Fit observations from a reviewed local job.

Output IDs are assigned by sorting the public transcript hashes. No original
BBOB case labels, evaluation order across cases, private diagnostics, post-hoc
scores or observer data are copied. Within-case order is unchanged. This
module has no means to dispatch a proposal, run a solver or release Dev/Test.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from protocols.bbob.run import files_hash
from transfer_review.checks.common import REPO, digest, require, rows
from transfer_review.plan import read
from transfer_review.review import encode, sha

from .development import require_phase

MACRO_START = frozenset(
    "kind visible_task_id short_task task_facts objective parameters budget seed prefix".split()
)
BBOB_START = frozenset(
    "kind start dimension number_of_objectives number_of_constraints initial_solution lower_bounds upper_bounds budget".split()
)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def vector(value, n):
    return type(value) is list and len(value) == n and all(map(number, value))


def records(folder, task, part, *, deep=True):
    """Check stored files against their evaluation-side receipt before use."""
    scope = require_phase(task, part)
    meta = read(folder / "summary.json")
    frozen = read(folder / "registered.json")
    require(
        meta["task"] == frozen["task"] == task
        and meta["part"] == frozen["part"] == part
        and meta["host_only"]
        and meta["test_evaluations"] == meta["model_calls"] == 0
        and not meta["feedback_dispatched"]
        and meta["registered"] == digest(folder / "registered.json")
        and frozen["program"] == digest(folder / "submission.py"),
        "Different run or submission",
    )
    if part == "dev":
        require(frozen["proposal"] and frozen["proposal"].strip(), "Missing Dev prediction")
    needed = {"cases.csv"} if task == "macro" else {"cases.csv", "rng.json", "targets.csv"}
    require(
        set(meta["files"]) == needed and all(digest(folder / p) == meta["files"][p] for p in needed),
        "Changed evaluation files",
    )
    if deep:
        require(
            meta["logs"] == {d: files_hash(folder / d) for d in ("openings", "steps", "diagnostics")},
            "Recorded input or transcript changed",
        )
    data = list(rows(folder / "cases.csv"))
    require(
        len(data) == len(scope) == meta["cases"]
        and {r["case_id"] for r in data} == set(scope)
        and all(r["part"] == part for r in data)
        and sum(int(r["calls"]) for r in data) == meta["calls"],
        "Wrong case set",
    )
    return data


def check_macro(opening, key, cache, steps):
    name, seed = key.rsplit("/", 1)
    source = read(cache / "macro/upstream/bbo/experiments/assets/main" / f"{name}__s{seed}.json")
    require(
        set(opening) == MACRO_START
        and opening["kind"] == "macro"
        and opening["seed"] == int(seed)
        and opening["visible_task_id"] == name
        and opening["parameters"] == source["parameter_definitions"]
        and opening["prefix"] == source["initial_history"]
        and len(opening["prefix"]) == 50
        and len(steps) == opening["budget"] == 200
        and all(
            opening[k] == source[k] for k in ("visible_task_id", "short_task", "task_facts", "objective")
        ),
        "Non-public placement opening",
    )
    params = {p["name"]: p for p in opening["parameters"]}
    require(
        len(params) == 64
        and all(
            set(r) == {"trial_id", "config", "objectives", "status"}
            and set(r["objectives"]) == {"hpwl"}
            and set(r["config"]) == set(params)
            for r in opening["prefix"]
        ),
        "Unexpected prefix fields",
    )
    for x in steps:
        require(
            set(x) == {"config", "hpwl", "elapsed_seconds"}
            and set(x["config"]) == set(params)
            and all(
                number(v) and params[k]["low"] <= v <= params[k]["high"] for k, v in x["config"].items()
            )
            and number(x["hpwl"])
            and number(x["elapsed_seconds"]),
            "Unexpected placement callback",
        )
    return sha(encode([x["objectives"]["hpwl"] for x in opening["prefix"]] + [x["hpwl"] for x in steps]))


def check_bbob(opening, row, steps):
    n = int(row["case_id"].split("/")[1][1:])
    require(
        set(opening) == BBOB_START
        and opening["kind"] == "bbob"
        and opening["number_of_objectives"] == 1
        and opening["number_of_constraints"] == 0
        and opening["dimension"] == n
        and opening["initial_solution"] == [0.0] * n
        and opening["lower_bounds"] == [-5.0] * n
        and opening["upper_bounds"] == [5.0] * n
        and vector(opening["start"], n)
        and sha(encode(opening["start"])) == row["start"]
        and 0 < len(steps) <= int(row["limit"]) == opening["budget"] == 100 * n,
        "Wrong BBOB public opening",
    )
    hit = int(row["first_hit"]) if row["first_hit"] else None
    require(hit is None or 1 <= hit <= len(steps), "Hit outside trace")
    for i, obs in enumerate(steps, 1):
        require(
            set(obs) == {"x", "y", "evaluations", "final_target_hit"}
            and type(obs["evaluations"]) is int
            and obs["evaluations"] == i
            and vector(obs["x"], n)
            and number(obs["y"])
            and obs["final_target_hit"] is (hit is not None and i >= hit),
            "Wrong BBOB public callback",
        )
    return sha(encode([[x["x"], x["y"]] for x in steps]))


def transcript(folder, cache, task, row):
    stem = row["case_id"].replace("/", "_")
    opening = read(folder / "openings" / (stem + ".json"))
    path = folder / "steps" / (stem + ".jsonl")
    data = path.read_bytes()
    steps = [json.loads(b) for b in data.splitlines()]
    require(len(steps) == int(row["calls"]), "Different number of rows")
    if task == "macro":
        observed = check_macro(opening, row["case_id"], cache, steps)
    else:
        require(task == "bbob", "Unknown task")
        observed = check_bbob(opening, row, steps)
    require(observed == row["trajectory"], "Different trajectory")
    # Canonicalization strips any extra whitespace or duplicate JSON keys.
    blob = encode(opening) + b"\n" + b"".join(encode(x) + b"\n" for x in steps)
    return blob, opening, steps


def prepare(task, folder, out, cache, *, verify=False):
    # No phase switch. The index and receipt must both describe complete Fit.
    cases = records(folder, task, "fit")
    require(out.is_dir() if verify else not out.exists(), "Use a new output directory or --verify")
    if not verify:
        out.mkdir(parents=True)
    entries = []
    for row in cases:
        blob, _, _ = transcript(folder, cache, task, row)
        entries.append((sha(blob), blob))
    # Writing in this order also avoids giving away the private run order via mtimes.
    names = set()
    size = 0
    for i, (expected, blob) in enumerate(sorted(entries), 1):
        name = f"entry_{i}.jsonl"
        names.add(name)
        path = out / name
        size += len(blob)
        if not verify:
            with path.open("xb") as stream:
                stream.write(blob)
        require(path.is_file() and not path.is_symlink() and digest(path) == expected, "Fit output changed")
    require({p.name for p in out.iterdir()} == names, "Unexpected file in public draft")
    return dict(
        task=task,
        part="fit",
        files=len(entries),
        calls=sum(int(x["calls"]) for x in cases),
        bytes=size,
        digest=files_hash(out),
        proposed=True,
        dispatched=False,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=("macro", "bbob"))
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--home", default=REPO.parent, type=Path)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    print(prepare(args.task, args.input, args.out, args.home / "bench-cache", verify=args.verify))
