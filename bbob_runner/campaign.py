"""Prepare without a key. Only a separate live command may construct the live gateway."""

from __future__ import annotations

import secrets
from pathlib import Path

from .config import ROOT, prepared, read_key, source_id, validate, verify
from .containers import Client, Solver, inspect
from .driver import Driver
from .gateway import Gateway, Ledger
from .native import Native, proposals
from .recovery import runtime
from .store import Blobs, load, locked, must, now, sha, write
from .trials import Trials


def prepare(track, root, cache, config):
    """Resolve all openings deterministically before any participant can consume them."""
    root = Path(root).resolve()
    cache = Path(cache).resolve()
    must(
        not root.exists() and not root.is_relative_to(ROOT) and not root.is_relative_to(cache),
        "Use a new run directory outside the repository and runtime cache",
    )
    must(root.name != "budgets", "Choose a different run name")
    slots = validate(track, config)
    verify(track)
    tools = inspect(cache)
    body = {
        "track": track,
        "config": config,
        "slots": [s.key for s in slots],
        "tools": tools,
        "root_id": sha(str(root)),
        "code": source_id(),
        "environment": sha(tools),
        "nonce": secrets.token_hex(16),
        "created": now(),
    }
    root.mkdir(parents=True, mode=0o700)
    openings = {}
    for rep in sorted({s.repeat for s in slots}):
        roster = proposals(slots, config["paired_seed"], rep)
        write(root / "openings" / f"{rep}.json", roster)
        openings[str(rep)] = sha(roster)
    body["openings"] = openings
    body["approval"] = sha(body)
    write(root / "run.json", body)
    return {
        "protocol": config["protocol"],
        "slots": len(slots),
        "programs": len(slots) * 3,
        "test_case_slots": sum(len(s.unit.cases("test")) * 3 for s in slots),
        "api_limit_cny": config["api_limit_cny"],
        "approval": body["approval"],
        "external_requests": 0,
        "objective_evaluations": 0,
    }


def budget_path(run):
    return run.root.parent / "budgets" / (run.config["budget_id"] + ".sqlite3")


def checked_ledger(run):
    if (run.root / "started.json").exists():
        must(budget_path(run).is_file(), "Restore the billing ledger before continuing")
    return Ledger(run)


def live(track, root, cache, approval, key_file, resume):
    run = prepared(track, root, cache)
    must(approval == run.identity, "Approval must match the exact prepared manifest")
    credential = Path(key_file).resolve()
    private = (
        ROOT,
        run.root,
        run.cache / "clients-linux/node_modules",
        run.cache / "policy-linux/deps",
    )
    must(
        not any(credential.is_relative_to(p.resolve()) for p in private),
        "Keep credentials outside the repository, run directory and container mounts",
    )
    with locked(run.root / ".lock"):
        marker = run.root / "started.json"
        must(not (run.root / "complete.json").exists(), "Campaign already complete")
        must(not (run.root / "paused.json").exists(), "Resolve the paused item before resuming")
        must(resume == marker.exists(), "Use run once and resume only for an existing run")
        verify(track)
        must(sha(inspect(run.cache)) == run.environment, "Restore the prepared toolchain")
        must(run.starts, "Missing opening manifest")
        ledger = checked_ledger(run)
        try:
            paid, held = ledger.totals()
            must(paid + held <= ledger.limit, "Budget exhausted or overcharged")
            secret = read_key(key_file)
            if not resume:
                write(marker, {"time": now(), "identity": run.identity})
            else:
                must(load(marker)["identity"] == run.identity, "Different run identity")
            with runtime(run) as clock:
                gateway = Gateway(run, ledger, secret, clock)
                client = Client(run, gateway, clock)
                engine = Native(run)
                try:
                    trials = Trials(run, Blobs(run.root), engine, Solver(run, clock), clock)
                    Driver(run, client, trials, ledger).execute()
                finally:
                    engine.close()
        finally:
            ledger.close()
    return status(run)


def status(run):
    p = run.root
    data = {
        "run": run.id,
        "approval": run.identity,
        "slots": len(run.slots),
        "registered": sum((run.folder(s) / "registration.json").exists() for s in run.slots),
        "started": (p / "started.json").exists(),
        "sealed": (p / "seal.json").exists(),
        "complete": (p / "complete.json").exists(),
    }
    if (p / "clock.json").exists():
        data["time"] = load(p / "clock.json")
    if (p / "paused.json").exists():
        data["paused"] = load(p / "paused.json")
    if budget_path(run).exists():
        ledger = Ledger(run)
        try:
            paid, held = ledger.totals()
            data.update(
                paid_cny_shared=str(paid),
                reserved_cny_shared=str(held),
                balance_cny_shared=str(ledger.limit - paid - held),
                requests_this_run=sum(1 for _ in ledger.rows()),
            )
        finally:
            ledger.close()
    elif data["started"]:
        data["budget"] = "ledger missing"
    return data
