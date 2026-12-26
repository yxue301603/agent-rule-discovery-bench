"""Check a sealed series against the private journal, mounts and native observer. No evaluations."""

from __future__ import annotations

import json
from collections import Counter
from math import isfinite

from bbob_crossgroup.metrics import dev_feedback, reduce_case

from .materials import digest
from .native import coordinates, crossings, visible_id
from .store import Blobs, load, must, sha


def verify_trace(folder, row):
    path = folder / "trace.jsonl"
    must(row["trace"] == sha(path.read_bytes()), "Trajectory digest mismatch")
    if row.get("status") == "missing":
        return
    offset = row.get("before", 0)
    count = offset
    pending = False
    first = None
    d = int(row["case"].split("/")[1][1:])
    with path.open() as file:
        for line in file:
            event = json.loads(line)
            if "action" in event:
                must(not pending, "Missing callback response")
                coordinates(event["action"], d)
                pending = True
            if "feedback" in event:
                must(pending, "Unexpected callback response")
                pending = False
                reply = event["feedback"]
                if reply.get("stop"):
                    continue
                count += 1
                must(
                    type(reply["evaluations"]) is int
                    and reply["evaluations"] == count
                    and type(reply["y"]) in (int, float)
                    and isfinite(reply["y"])
                    and type(reply["final_target_hit"]) is bool,
                    "Invalid callback data",
                )
                if reply["final_target_hit"] and first is None:
                    first = count
    if row["status"] != "failed":
        must(
            not pending and count - offset == row.get("calls", row.get("metrics", {}).get("calls")),
            "Callback trace and native FE count differ",
        )
        if "metrics" in row:
            must(
                row["metrics"]["first_hit"] == first, "First target hit differs from callback trace"
            )


def trial(run, slot, phase, case, path, program):
    row = load(path / "native.json")
    must(
        row["slot"] == slot.key
        and row["part"] == phase
        and row["case"] == case
        and row["program"] == program
        and row["environment"] == run.environment
        and row["seed"] == run.seed_for(slot, phase, case)
        and row["opening"] == visible_id(run.opening(slot, case)["opening"]),
        "Native binding changed",
    )
    if row.get("trace"):
        verify_trace(path, row)
    if row["status"] == "scored":
        must(row.get("trace"), "Scored case has no trajectory")
        reduce_case(slot.unit, phase, row)
        m = row["metrics"]
        must(
            crossings(path, case, m["calls"], m["first_hit"]) == m["crossings"],
            "Reported targets differ from original observer data",
        )
    else:
        must(row["status"] == "missing" and "metrics" not in row, "Unexpected trial status")
    return row


def training(run, slot, state, counts):
    used = Counter()
    directory = run.folder(slot) / "train" / "turns"
    for p in sorted(directory.glob("*/fit/native.json")):
        r = load(p)
        c = r["case"]
        must(
            c in slot.unit.cases("fit")
            and r["before"] == used[c]
            and 0 <= r["calls"] <= r["requested"] <= slot.unit.cap - used[c]
            and r["opening"] == visible_id(run.opening(slot, c)["opening"]),
            "Fit receipt changed",
        )
        verify_trace(p.parent, r)
        used[c] += r["calls"]
        counts["fit_fe"] += r["calls"]
    if state["status"] == "selected":
        must(
            all(used[c] == state["used"][a] for a, c in state["aliases"].items()),
            "Fit ledger differs from checkpoint",
        )
    for idx, p in enumerate(sorted(directory.glob("*/dev/request.json")), 1):
        request = load(p)
        counts["dev_requests"] += 1
        must(
            idx == request["request"] and request["version"] in state["versions"],
            "Unexpected Dev request",
        )
        if not (p.parent / "finished.json").exists():
            must(state["status"] == "missing", "Unresolved Dev on a selected training run")
            counts["interrupted_dev"] += 1
            continue
        rows = [
            trial(run, slot, "dev", case, p.parent / case, request["program"])
            for case in slot.unit.cases("dev")
        ]
        expected = (
            dev_feedback(slot.unit, rows)
            if all(r["status"] == "scored" for r in rows)
            else {"status": "failed"}
        )
        finished = load(p.parent / "finished.json")
        must(
            finished["feedback"] == expected
            and finished["version"] == request["version"]
            and finished["request"] == idx
            and finished["cases"] == len(rows)
            and finished["used_fe"]
            == sum(r["metrics"]["calls"] if "metrics" in r else r["used_fe"] or 0 for r in rows),
            "Dev aggregate mismatch",
        )


def audit(run, receipts):
    seal = load(run.root / "seal.json")
    complete = load(run.root / "complete.json")
    rows = {}
    with receipts.open() as f:
        for line in f:
            row = json.loads(line)
            key = row["slot"], row["arm"], row["case"]
            must(key not in rows, "Duplicate receipt")
            rows[key] = row
    must(
        seal["run"] == run.identity
        and set(seal["registered"]) == {s.key for s in run.slots}
        and len(rows) == complete["rows"],
        "Roster or final receipt count changed",
    )
    counts = Counter()
    blobs = Blobs(run.root)
    checked = set()
    for slot in run.slots:
        home = run.folder(slot)
        reg = load(home / "registration.json")
        transfer = load(home / "transfer.json")
        train = load(home / "train" / "state.json")["state"]
        must(
            reg["slot"] == slot.key
            and reg["identity"] == run.identity
            and sha(reg) == seal["registered"][slot.key]
            and sha(transfer) == reg["transfer"]
            and sha(train) == reg["train"],
            "Training or registration changed",
        )
        training(run, slot, train, counts)
        for arm in run.arms:
            plan = reg["plans"][arm]
            if "submission" in plan:
                sub = plan["submission"]
                manifest = sub["files"]
                expected = sha([manifest[sub["name"]], manifest])
                material = transfer["inputs"][arm]
                must(
                    expected == sub["program"] == plan["binding"]["program"]
                    and plan["binding"]["method"] == (None if arm == "A" else digest(material)),
                    "Program or input differs from registration",
                )
                for key in set(manifest.values()) | set(material.values()):
                    if key not in checked:
                        blobs.get(key)
                        checked.add(key)
            for case in slot.unit.cases("test"):
                path = home / "test" / arm / case
                row = rows.pop((slot.key, arm, case))
                must(
                    row == load(path / "receipt.json")
                    and row["run"] == run.id
                    and row["model"] == run.model(slot)
                    and row["protocol"] == run.spec.PROTOCOL
                    and row["part"] == "test",
                    "Test identity changed",
                )
                if "missing" in plan:
                    must(
                        row["status"] == "missing"
                        and row["reason"] == plan["missing"]
                        and row["used_fe"] == 0,
                        "Missing submission given credit",
                    )
                else:
                    raw = trial(run, slot, "test", case, path, plan["binding"]["program"])
                    must(raw["status"] == row["status"], "Test status changed")
                    if raw["status"] == "scored":
                        must(
                            all(row[k] == v for k, v in plan["binding"].items())
                            and all(row[k] == raw[k] for k in ("opening", "seed", "metrics")),
                            "Score or pairing has no matching native record",
                        )
                    else:
                        must(
                            row["reason"] == raw["reason"] and row["used_fe"] == raw["used_fe"],
                            "Missing receipt changed",
                        )
                counts["test_" + row["status"]] += 1
    must(not rows, "Unexpected receipt beyond selected roster")
    return {"verified_slots": len(run.slots), **counts, "additional_evaluations": 0}
