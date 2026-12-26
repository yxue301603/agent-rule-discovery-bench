"""Host-only transaction journal. A pending external charge or FE is never a free retry."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from time import monotonic

from .config import seconds
from .containers import Deadline
from .store import Stop, load, must, now, sha, write


def immutable(path, value):
    if path.exists():
        must(load(path) == value, "Committed record differs: " + path.name)
    else:
        write(path, value)


def abort_reason(run, path, message):
    """Return the authorized missing reason or pause WITHOUT another invocation."""
    decision = path / "missing.json"
    if decision.is_file():
        return load(decision)["reason"]
    if run.config["on_failure"] == "missing":
        write(decision, {"reason": message, "timestamp": now(), "source": "configured"})
        return message
    info = {"task": path.relative_to(run.root).as_posix(), "reason": message, "run": run.identity}
    info["id"] = sha(info)
    immutable(run.root / "paused.json", info)
    raise Stop("Paused. Use status to inspect the unresolved item. No automatic resend.")


def resolve(run, identifier, reason):
    p = run.root / "paused.json"
    item = load(p)
    must(
        identifier == item["id"]
        and item["run"] == run.identity
        and sha({k: v for k, v in item.items() if k != "id"}) == identifier,
        "Check the unresolved item id",
    )
    path = (run.root / item["task"]).resolve()
    must(path.is_relative_to(run.root / "slots") and path.is_dir(), "Bad recovery location")
    must(isinstance(reason, str) and reason.strip(), "Explain why this item is missing")
    decision = path / "missing.json"
    if not decision.exists():
        write(decision, dict(item, source="explicit", reason=reason, timestamp=now()))
    p.unlink()


@contextmanager
def runtime(run):
    """Charge active wall time including process startup. Never reset the allowance on resume."""
    path = run.root / "clock.json"
    record = load(path) if path.exists() else {"elapsed": 0}
    used = record["elapsed"]
    if record.get("active_since"):
        # A hard kill has no closing timestamp. Do not give unconfirmed time back.
        used += max(
            0,
            (
                datetime.fromisoformat(now()) - datetime.fromisoformat(record["active_since"])
            ).total_seconds(),
        )
    end = seconds(run.config["run_seconds"])
    must(end is None or used < end, "Approved runtime reached")
    start = monotonic()
    write(path, {"elapsed": used, "active_since": now()}, replace=True)
    try:
        yield Deadline(end - used if end is not None else None)
    finally:
        write(path, {"elapsed": used + monotonic() - start}, replace=True)


def state_at(folder, initial):
    p = folder / "state.json"
    if not p.exists():
        write(p, {"state": initial, "digest": sha(initial)})
    data = load(p)
    must(sha(data["state"]) == data["digest"], "Changed agent checkpoint")
    return data["state"]


def commit(folder, path, old, new):
    must(new["turn"] == old["turn"] + 1, "Bad turn index")
    record = {"before": sha(old), "after": sha(new), "state": new}
    immutable(path / "committed.json", record)
    write(folder / "state.json", {"state": new, "digest": sha(new)}, replace=True)
    return new
