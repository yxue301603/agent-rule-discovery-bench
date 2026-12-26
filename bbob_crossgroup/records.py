"""Attach host provenance to future COCO results without exposing it to a solver."""

from __future__ import annotations
from hashlib import sha256

from .design import ARMS, BY_SLOT, PROTOCOL, require
from .handoff import independent, package_id
from .metrics import reduce_case


def text(s):
    return isinstance(s, str) and bool(s.strip())


def canonical_prompt(slot):
    return sha256(independent(slot).prompt.encode()).hexdigest()


def bind(slot, model, arm, materials, program, run, environment):
    """Freeze one submitted Test program per condition per slot before scoring.

    'environment' identifies the common toolchain excluding method files.
    The program digest must be the one returned by the trusted native host.
    """
    require(
        arm in ARMS and all(map(text, (model, program, run, environment))),
        "Missing arm, actual model, program, run or environment",
    )
    require(materials.prompt == independent(slot).prompt, "Unequal task text")
    require(bool(materials.files) == (arm != "A"), "Unexpected method delivery")
    return {
        "protocol": PROTOCOL,
        "run": run,
        "slot": slot,
        "model": model,
        "arm": arm,
        "prompt": canonical_prompt(slot),
        "environment": environment,
        "method": package_id(materials.files) if arm != "A" else None,
        "program": program,
    }


def completed(binding, native):
    """Convert a committed, checked native receipt. Do not accept solver-provided metrics."""
    require(
        native.get("part") == "test" and native["program"] == binding["program"],
        "Receipt program or phase differs",
    )
    row = {
        **binding,
        "status": "scored",
        "part": "test",
        **{k: native[k] for k in ("case", "opening", "seed", "metrics")},
    }
    check(row)
    return row


def missing(slot, model, arm, case, run, reason, *, used_fe=None):
    """No result even if the host spent some resources. None denotes unknown use."""
    row = {
        "protocol": PROTOCOL,
        "run": run,
        "slot": slot,
        "model": model,
        "arm": arm,
        "case": case,
        "part": "test",
        "status": "missing",
        "reason": reason,
        "used_fe": used_fe,
    }
    check(row)
    return row


def check(row):
    s = BY_SLOT[row["slot"]]
    require(
        row.get("protocol") == PROTOCOL
        and row["arm"] in ARMS
        and row.get("part") == "test"
        and row["case"] in s.unit.cases("test")
        and text(row["model"])
        and text(row["run"]),
        "Wrong Test identity",
    )
    if row["status"] == "missing":
        n = row.get("used_fe")
        require(
            text(row.get("reason"))
            and "metrics" not in row
            and (n is None or (type(n) is int and 0 <= n <= s.unit.cap)),
            "Missing case must be explained and cannot have a score",
        )
        return None
    require(
        row["status"] == "scored"
        and text(row["program"])
        and text(row["opening"])
        and type(row["seed"]) is int
        and text(row["environment"])
        and row["prompt"] == canonical_prompt(s.key)
        and (row["method"] is None if row["arm"] == "A" else text(row["method"])),
        "Incomplete provenance for a scored result",
    )
    return reduce_case(s.unit, "test", row)
