"""Rerun only the two Dev buildings using the pinned, unmodified controller.

Each FMU has its own working directory. Jobs affect the diagnostic time ratio.
The original host validates scenario, day, supply mask, advances and terminal.
"""

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path

from protocols.boptest import run
from transfer_review.checks.common import (
    ARCHIVE,
    REPO,
    index,
    lock_input,
    require,
    rows,
)

from .feedback import aggregate, dev_ids


def buildings():
    result = Counter(r["group"] for r in index("boptest") if r["part"] == "dev")
    require(sorted(result.values()) == [6, 15], "Expected both Dev buildings")
    return result


def baseline(cache, out, name, jobs, resume):
    require(
        name in buildings() and type(jobs) is int and jobs > 0,
        "Expected a Dev building",
    )
    root = cache / "boptest"
    require(sum(c[0] == name for c in run.schedule(root)) == buildings()[name], "Inventory")
    dest = out / name
    require(not dest.is_symlink(), "Refuse linked output")
    dest.mkdir(parents=True, exist_ok=resume)
    command = [
        "docker",
        "run",
        "--platform=linux/amd64",
        "--pull=never",
        "--rm",
        "--network=none",
        "--cap-drop=ALL",
        "--read-only",
        "--tmpfs",
        "/tmp:mode=1777,exec",
        "-v",
        f"{REPO / 'protocols'}:/source/protocols:ro",
        "-v",
        f"{root}:/native:ro",
        "-v",
        f"{dest}:/runs",
        "-w",
        "/source",
        "rule-bop:0.9.0",
        "run",
        "--root",
        "/native",
        "--building",
        name,
        "--output",
        "/runs",
        "--jobs",
        str(jobs),
    ]
    # The host mkdir above enforces fresh vs resume. The Docker bind mount
    # itself must exist, so the native script always validates that directory.
    subprocess.run([*command, "--resume"], check=True)
    cases = [case for case in run.schedule(root) if case[0] == name]
    expected = run.summarize(root, cases, dest)
    require(
        expected == json.loads((dest / "summary.json").read_bytes()),
        "Host result mismatch",
    )


def verify(cache, directory):
    """Compare archived and rerun KPI values. No imputation of missing public keys."""
    root = cache / "boptest"
    cases = [s for s in run.schedule(root) if s[0] in buildings()]
    native = {}
    matched = 0
    published_max = Counter()
    missed = Counter()
    for b in buildings():
        inventory = [c for c in cases if c[0] == b]
        summary = run.summarize(root, inventory, directory / b)
        require(summary == json.loads((directory / b / "summary.json").read_bytes()), "BOPTEST summary")
        for row in summary["rows"]:
            name, tariff, period, day = row["case"]
            key = f"{name}/{period}/{day}/{tariff}"
            native[key] = row["kpis"]
            matched += int(row["reference_available"])
            if not row["reference_available"]:
                missed[name] += 1
            for k, v in row["difference"].items():
                published_max[k] = max(published_max[k], abs(v))
    require(native.keys() == dev_ids("boptest"), "Incorrect validation inventory")
    archive = ARCHIVE / "boptest.csv"
    lock_input(archive)
    differences = Counter()
    largest = Counter()
    compared = 0
    for row in rows(archive):
        key = "/".join(row[name] for name in ("building", "period", "day", "price"))
        if key in native:
            compared += 1
            for k in run.KPI:
                x = native[key][k]
                y = float(row[k]) if row[k] else None
                require((x is None) == (y is None), "Inapplicable metric changed")
                if x is not None:
                    differences[k] += int(x != y)
                    largest[k] = max(largest[k], abs(x - y))
    require(compared == 21, "Incomplete historical overlap")
    return {
        "task": "boptest",
        "version": run.VERSION,
        "dev_scenarios": len(native),
        "matched_public_keys": matched,
        "unmatched_public_by_building": dict(missed),
        "published_max_abs_difference": dict(published_max),
        "advances": len(native) * 14,
        "terminal_replies": len(native),
        "differences_from_local_archive": dict(differences),
        "max_absolute_difference": dict(largest),
        "feedback": aggregate("boptest", native),
        "model_calls": 0,
        "test_evaluations": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--building", choices=tuple(buildings()), required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    baseline(args.cache.resolve(), args.out.resolve(), args.building, args.jobs, args.resume)
