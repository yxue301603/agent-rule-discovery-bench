"""One closed Fit -> Dev -> explicit selection, using pre-existing fixed programs.

This regression is independent of any client/API. The named CLI slot is a
fixture for testing scope binding only. No law or agent quality is claimed.
"""

import argparse
import subprocess
import sys
from pathlib import Path

from preflight.bridge import CONTRACTS
from preflight.development import IMAGES
from preflight.fit_view import records
from transfer_review.checks.common import BASE, REPO, digest, publish, require
from transfer_review.plan import read
from transfer_review.review import Scope, encode, sha

from .priority import read_summary
from .prompts import prompts
from .training import Training

PROPOSAL = {
    "claim": "reference-only transport regression",
    "prediction": "all native starts, per-case counts and paths should match the fixed reference",
    "counterexample": "a different proposal or native score under the same recorded start",
}


def runtime(task):
    return {
        "adapter": digest(CONTRACTS / "worker.py"),
        "runtime": "numeric",
        "image": IMAGES["numeric"],
        "recording": digest(CONTRACTS / "recording.txt"),
        "interface": digest(CONTRACTS / (task + ".txt")),
        "runtime_description": digest(CONTRACTS / "numeric.txt"),
        "starts": digest(BASE / "reference/nelder_mead_rng.json") if task == "bbob" else None,
    }


def assert_bound(task, phase, folder, expected):
    reg = read(folder / "registered.json")
    require(
        reg["part"] == phase
        and reg["task"] == task
        and reg["program"] == expected
        and runtime(task) == {k: reg[k] for k in runtime(task)},
        "Program or environment mismatch",
    )
    return reg


def bind_fit(task, text, fit):
    """Rebuild a registration from hashed, verified native input records."""
    program = (CONTRACTS / ("example_" + task + ".py")).read_bytes()
    train = Training(
        Scope(task, None, "codex", "offline-reference-only", 1, "fixed-reference"),
        b"Known published reference, no learning",
        text,
    )
    samples = records(fit, task, "fit")
    assert_bound(task, "fit", fit, sha(program))
    for row in samples:
        train.fit(row["case_id"], int(row["calls"]), encode(row), finished=True)
    version = train.register(
        program,
        dependencies=encode(runtime(task)),
        changes="unchanged original callback",
        entries={},
        self_check=True,
    )
    request = train.request(version, **PROPOSAL)
    return train, {
        "version": version,
        "request": request,
        "program": sha(program),
        "runtime": runtime(task),
        "fit_receipt": digest(fit / "summary.json"),
        **PROPOSAL,
    }


def close_dev(task, train, prereg, dev):
    version = prereg["version"]
    request = prereg["request"]
    reg = assert_bound(task, "dev", dev, prereg["program"])
    require(reg["proposal"] == PROPOSAL["prediction"], "Unexpected preregistration")
    fields = read_summary(task, dev)
    _, offered = train.receipt(
        request,
        fields,
        version=version,
        program_sha256=reg["program"],
        dependencies_sha256=sha(encode({k: reg[k] for k in runtime(task)})),
    )
    train.revise(b"Transport check only. No new relation.")
    train.select(version, "Reference fixture with no transferable material", reviews={})
    detail = train.audit()
    require(
        detail["selected_dev_completed"] and detail["dev_charged"] == 1 and detail["same_hp"],
        "Closed reference run",
    )
    note = read(dev / "summary.json")
    report = {
        "task": task,
        "fit_cases": len(train.used),
        "fit_calls": sum(train.used.values()),
        "dev_cases": note["cases"],
        "dev_calls": note["calls"],
        "dev_fields": len(offered),
        "matched_program": reg["program"],
        "model_calls": 0,
        "test_evaluations": 0,
        "empty_handoff": True,
    }
    return offered, detail, report


def evaluate_split(task, part, home, out):
    """Load a clean upstream Python process per phase, including the native logger."""
    require(task in ("macro", "bbob") and part in ("fit", "dev"), "Training splits only")
    source = CONTRACTS / ("example_" + task + ".py")
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "preflight.development",
        task,
        part,
        "--solver",
        str(source),
        "--runtime",
        "numeric",
        "--home",
        str(home),
        "--out",
        str(out),
    ]
    if task == "bbob":
        cmd.extend(["--rng", str(BASE / "reference/nelder_mead_rng.json")])
    if part == "dev":
        cmd.extend(["--prediction", PROPOSAL["prediction"]])
    subprocess.run(cmd, cwd=REPO, check=True)


def run(task, home, out, fit=None):
    out.mkdir(parents=True, exist_ok=False)
    cache = home / "bench-cache"
    text = prompts(cache)[task + "/solve"]
    if fit is None:
        fit = out / "fit"
        evaluate_split(task, "fit", home, fit)
    train, prereg = bind_fit(task, text, fit)
    # This must be recorded before starting Dev.
    publish(prereg, out / "request.json")
    dev = out / "dev"
    evaluate_split(task, "dev", home, dev)
    offered, detail, report = close_dev(task, train, prereg, dev)
    publish(offered, out / "aggregate.json")
    publish(detail, out / "host-audit.json")
    publish(report, out / "summary.json")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("macro", "bbob"))
    parser.add_argument("--home", type=Path, default=REPO.parent)
    parser.add_argument("--fit", type=Path, help="Reuse only an identical audited Fit reference run")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.task, args.home.resolve(), args.out.resolve(), args.fit.resolve() if args.fit else None)
