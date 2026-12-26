"""Track-specific entry points. Only run / resume accept a key file."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .campaign import checked_ledger, live, prepare, status
from .config import STUDIES, prepared, template, verify
from .containers import inspect
from .evidence import billing, exports, review
from .recovery import resolve
from .store import Stop, load, locked, write


def parser(track):
    app = argparse.ArgumentParser(description=STUDIES[track].PROTOCOL)
    sub = app.add_subparsers(dest="mode", required=True)
    for name, help_text in [
        (
            "audit",
            "Verify submitted programs, counters, traces and native scores without execution",
        ),
        ("plan", "Generate host-only schedules, no model and no objective"),
        ("template", "Write an unfilled JSON configuration"),
        ("doctor", "Check the schedule, packages, Linux clients and images"),
        ("prepare", "Build a manifest and unscored native proposals without a key"),
        ("run", "LIVE: spend against a prepared manifest for the first time"),
        ("resume", "LIVE: continue the same run without reissuing a reserved request"),
        ("status", "Inspect progress and the shared budget, no scores"),
        ("charges", "Read actual and outstanding provider receipts"),
        ("reconcile", "Bind one documented provider amount to an outstanding reservation"),
        ("resolve", "Mark a paused item missing. Does not resume execution"),
        ("report", "Reduce a frozen Test receipt JSONL"),
        ("review", "Append a post-run evidence assessment for a training slot"),
        ("export", "Write post-run scores, cost, usage and evidence tables"),
    ]:
        p = sub.add_parser(name, help=help_text)
        if name in {"plan", "template", "prepare", "report", "export"}:
            p.add_argument("--out", type=Path, required=True)
        if name in {"doctor", "prepare", "run", "resume"}:
            p.add_argument("--cache", type=Path, required=True)
        if name == "prepare":
            p.add_argument("--config", type=Path, required=True)
        if name not in {"plan", "template", "doctor", "prepare", "report"}:
            p.add_argument("--root", type=Path, required=True)
        if name in {"run", "resume"}:
            p.add_argument("--approve", required=True, help="Full manifest digest")
            p.add_argument("--key-file", required=True, type=Path)
        if name == "report":
            p.add_argument("--input", type=Path, required=True)
        if name == "plan" and track == "cross":
            p.add_argument("--index", type=Path, default=STUDIES[track].INDEX)
        if name == "reconcile":
            p.add_argument("--request", required=True)
            p.add_argument("--cny", required=True)
            p.add_argument("--reference", required=True)
        if name == "resolve":
            p.add_argument("--mark-missing", required=True, help="Paused item id")
            p.add_argument("--reason", required=True)
        if name == "review":
            p.add_argument("--slot", required=True)
            p.add_argument("--decision", required=True, choices=("supported", "limited", "unknown"))
            p.add_argument("--reference", required=True)
    return app


def dispatch(track, a):
    mode = a.mode
    if mode == "plan":
        if track == "same":
            return STUDIES[track].plan(a.out)
        from bbob_crossgroup.plan import make

        return make(a.out, a.index)
    if mode == "report":
        if track == "same":
            from bbob_same.report import make
        else:
            from bbob_crossgroup.report import make
        return make(a.input, a.out)
    if mode == "template":
        write(a.out, (json.dumps(template(track), indent=2) + "\n").encode())
        return {"template": str(a.out)}
    if mode == "doctor":
        verify(track)
        return {
            "protocol": STUDIES[track].PROTOCOL,
            "slots": len(STUDIES[track].SLOTS),
            "objective_evaluations": 0,
            "external_requests": 0,
            "environment": inspect(a.cache.resolve()),
        }
    if mode == "prepare":
        return prepare(track, a.out, a.cache, load(a.config))
    if mode in ("run", "resume"):
        return live(track, a.root, a.cache, a.approve, a.key_file, mode == "resume")
    run = prepared(track, a.root, Path("."), check_source=False)
    if mode == "status":
        return status(run)
    if mode == "charges":
        return billing(run)
    with locked(run.root / ".lock"):
        if mode == "audit":
            from .audit import audit
            from .evidence import receipt_path

            return audit(run, receipt_path(run))
        if mode == "reconcile":
            ledger = checked_ledger(run)
            try:
                ledger.reconcile(a.request, a.cny, a.reference)
            finally:
                ledger.close()
        elif mode == "resolve":
            resolve(run, a.mark_missing, a.reason)
        elif mode == "review":
            review(run, a.slot, a.decision, a.reference)
        elif mode == "export":
            return exports(run, a.out)
        return status(run)


def main(track):
    args = parser(track).parse_args()
    old = os.umask(0o077)
    try:
        print(json.dumps(dispatch(track, args), indent=2, ensure_ascii=False))
    except (Stop, ValueError, KeyError, OSError) as exc:
        print("Stopped:", exc, file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        os.umask(old)
