"""Read-only post-run exports. No test evidence is part of a participant's workspace."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from decimal import Decimal

from .campaign import checked_ledger
from .store import load, must, now, pack, sha, write


def table(path, rows):
    rows = list(rows)
    if not rows:
        return

    def safe(x):
        if isinstance(x, (dict, list)):
            x = pack(x).decode()
        if isinstance(x, str) and x.lstrip().startswith(("=", "-", "+", "@")):
            return "'" + x
        return x

    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        writer.writerows({k: safe(v) for k, v in row.items()} for row in rows)


def receipt_path(run):
    complete = load(run.root / "complete.json")
    path = run.root / "receipts.jsonl"
    must(
        complete["run"] == run.identity
        and complete["receipts"] == sha(path.read_bytes())
        and complete["seal"] == sha(load(run.root / "seal.json")),
        "Completed receipts or seal changed",
    )
    return path


def billing(run):
    ledger = checked_ledger(run)
    try:
        return list(ledger.rows())
    finally:
        ledger.close()


def review(run, slot, decision, reference):
    """Append a human assessment. Do not alter sealed packages or raw scores."""
    receipt_path(run)
    must(
        slot in {s.key for s in run.slots} and reference.strip(),
        "Provide slot and evidence reference",
    )
    root = run.root / "slots" / slot
    data = load(root / "transfer.json")
    if decision == "supported":
        must(
            data["review"]["status"] == "review_required" and not data["review"]["identical"],
            "This slot cannot support a distinct handoff",
        )
    write(
        root / "review.json",
        {
            "run": run.identity,
            "decision": decision,
            "reference": reference,
            "transfer": sha(data),
            "time": now(),
        },
    )


def usage(run, charges):
    by_actor = {}
    for r in charges:
        by_actor.setdefault((r["slot"], r["session"]), []).append(r)
    for slot in run.slots:
        home = run.folder(slot)
        for session in ("train", *run.arms):
            folder = home / session
            state = load(folder / "state.json")["state"]
            rows = by_actor.get((slot.key, session), [])
            received = {m for r in rows if r["status"] == "received" for m in r["models"]}
            must(not received or received == {run.model(slot)}, "Inconsistent return models")
            turns = folder / "turns"
            devs = list(turns.glob("*/dev/request.json"))
            sources = {
                "fit": turns.glob("*/fit/native.json"),
                "dev": turns.glob("*/dev/**/native.json"),
                "test": (home / "test" / session).glob("**/native.json")
                if session != "train"
                else [],
            }
            result = {
                "slot": slot.key,
                "cli": slot.client,
                "repeat": slot.repeat,
                "model": run.model(slot),
                "model_confirmed": bool(received),
                "session": session,
                "status": state["status"],
                "reason": state.get("reason"),
                "turns": state["turn"],
                "selected": state.get("selected"),
                "dev_requests": len(devs),
                "api_requests": len(rows),
                "api_seconds": sum(r.get("seconds", 0) for r in rows),
                "paid_cny": str(sum(Decimal(r["paid_cny"] or 0) for r in rows)),
                "unsettled_cny": str(sum(Decimal(r["unsettled_cny"]) for r in rows)),
            }
            for k in ("input_uncached", "output_tokens", "cache_read", "cache_write"):
                result[k] = sum(r.get(k) or 0 for r in rows)
                result[k + "_unknown"] = sum(r.get(k) is None for r in rows)
            for label, paths in sources.items():
                total = unknown = 0
                duration = 0.0
                for p in paths:
                    row = load(p)
                    duration += (
                        datetime.fromisoformat(row["finished"])
                        - datetime.fromisoformat(row.get("started", row.get("start")))
                    ).total_seconds()
                    calls = row.get(
                        "calls", row.get("metrics", {}).get("calls", row.get("used_fe"))
                    )
                    unknown += calls is None
                    total += calls or 0
                if label == "fit":
                    starts = turns.glob("*/fit/started.json")
                elif label == "dev":
                    starts = turns.glob("*/dev/**/started.json")
                else:
                    starts = (
                        (home / "test" / session).glob("**/started.json")
                        if session != "train"
                        else []
                    )
                unknown += sum(not (p.parent / "native.json").exists() for p in starts)
                result[label + "_fe_confirmed"] = total
                result[label + "_fe_unknown_trials"] = unknown
                result[label + "_trial_seconds"] = duration
            yield result


def exports(run, out):
    from .audit import audit

    test = receipt_path(run)
    verified = audit(run, test)
    if run.track == "same":
        from bbob_same.report import make
    else:
        from bbob_crossgroup.report import make
    summary = make(test, out)
    write(out / "audit.json", verified)
    charges = billing(run)
    table(out / "requests.csv", charges)
    table(out / "usage.csv", usage(run, charges))
    events = []
    validations = []
    reviews = []
    behavior = []
    for slot in run.slots:
        home = run.folder(slot)
        plan = load(home / "registration.json")
        bundle = load(home / "transfer.json")
        must(sha(bundle) == plan["transfer"], "Frozen handoff differs")
        review_file = home / "review.json"
        human = load(review_file) if review_file.exists() else {}
        must(not human or human["transfer"] == sha(bundle), "Review for another version")
        reviews.append(
            dict(
                slot=slot.key,
                selected=bundle["selected"],
                digests=bundle["digests"],
                **bundle["review"],
                decision=human.get("decision", "not_reviewed"),
                reference=human.get("reference"),
                source=str((home / "transfer.json").relative_to(run.root)),
            )
        )
        for p in sorted((home / "train" / "turns").glob("*/request.json")):
            folder = p.parent
            event = load(folder / "event.json") if (folder / "event.json").exists() else {}
            req = load(p)
            events.append(
                {
                    "slot": slot.key,
                    "turn": req["turn_id"],
                    "stage": req["stage"],
                    "workspace": req["workspace"],
                    "prompt": req["prompt"],
                    "path": str(folder.relative_to(run.root)),
                    "finished": event.get("finished"),
                    "tool_seconds": event.get("tool_seconds"),
                    "status": event.get("status", "unresolved"),
                }
            )
            dev = folder / "dev"
            if (dev / "request.json").is_file():
                validations.append(
                    {
                        "slot": slot.key,
                        "path": str(dev.relative_to(run.root)),
                        **load(dev / "request.json"),
                        **(
                            load(dev / "finished.json")
                            if (dev / "finished.json").exists()
                            else {"feedback": {"status": "interrupted"}}
                        ),
                    }
                )
        for p in sorted(home.glob("test/**/native.json")):
            rec = load(p)
            opened = {}
            if rec.get("trace"):
                with (p.parent / "trace.jsonl").open() as handle:
                    for line in handle:
                        event = json.loads(line)
                        if "material_open" in event:
                            opened.setdefault(event["material_open"], event["before"])
            behavior.append(
                {
                    "slot": slot.key,
                    "arm": p.relative_to(home).parts[1],
                    "case": rec["case"],
                    "program": rec["program"],
                    "status": rec["status"],
                    "trace": rec.get("trace"),
                    "first_open_before_fe": opened,
                    "folder": str(p.parent.relative_to(run.root)),
                    "started": rec.get("started"),
                    "finished": rec["finished"],
                }
            )
    table(out / "training_events.csv", events)
    table(out / "dev_log.csv", validations)
    table(out / "review.csv", reviews)
    table(out / "behavior.csv", behavior)
    return summary
