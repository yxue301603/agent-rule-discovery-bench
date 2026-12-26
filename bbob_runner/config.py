"""Execution choices are explicit inputs. No live route or spending defaults."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import cached_property
from pathlib import Path
from typing import Any

from bbob_crossgroup import design as cross
from bbob_same import design as same

from .store import Stop, load, must, sha

ROOT = Path(__file__).resolve().parents[1]
NODE_IMAGE = "node:24.24.0-bookworm-slim"
PY_IMAGE = "python:3.13.7-slim-bookworm"
CLI_PINS = {
    "claude": ("@anthropic-ai/claude-code", "2.1.353"),
    "codex": ("@openai/codex", "0.178.0-alpha.5"),
    "dsh": ("@deepseek-ai/dsh", "0.3.0-rc.4"),
}
ROUTES = {"claude": "/v1/messages", "codex": "/v1/responses", "dsh": "/v1/chat/completions"}
STUDIES = {"same": same, "cross": cross}
PHASES = ("fit", "dev", "test")


def template(track):
    return {
        "protocol": STUDIES[track].PROTOCOL,
        "slots": None,
        "paired_seed": None,
        "api_limit_cny": None,
        "budget_id": None,
        "on_failure": None,
        "run_seconds": None,
        "api_timeout_seconds": None,
        "worker_timeout_seconds": None,
        "clients": {
            c: {"requested": None, "returned": None, "reserve_cny": None} for c in CLI_PINS
        },
    }


def money(x, *, positive=True):
    try:
        v = Decimal(str(x))
    except (InvalidOperation, ValueError):
        raise Stop("Expected an explicit amount in yuan") from None
    must(v.is_finite() and (v > 0 if positive else v >= 0), "Invalid amount")
    return v


def seconds(x):
    if x == "unlimited":
        return None
    must(type(x) is int and x > 0, "Specify seconds or the literal 'unlimited'")
    return x


def validate(track, config):
    spec = STUDIES[track]
    must(
        isinstance(config, dict) and config.keys() == template(track).keys(),
        "Unexpected config keys",
    )
    must(config["protocol"] == spec.PROTOCOL, "Wrong protocol")
    for k in ("run_seconds", "api_timeout_seconds", "worker_timeout_seconds"):
        seconds(config[k])
    must(config["on_failure"] in ("pause", "missing"), "Choose pause or missing")
    must(
        type(config["paired_seed"]) is int and 0 <= config["paired_seed"] < 2**32,
        "Supply the matching seed as an unsigned 32-bit integer",
    )
    money(config["api_limit_cny"])
    must(
        isinstance(config["budget_id"], str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", config["budget_id"]),
        "Set a shared budget id",
    )
    ids = config["slots"]
    if ids == "all":
        ids = list(spec.BY_SLOT)
    must(
        type(ids) is list
        and ids
        and all(type(k) is str and k in spec.BY_SLOT for k in ids)
        and len(set(ids)) == len(ids),
        "Choose 'all' or a list of distinct complete slot IDs",
    )
    slots = [spec.BY_SLOT[key] for key in ids]
    clients = config["clients"]
    must(isinstance(clients, dict) and set(clients) == set(CLI_PINS), "Keep three client blocks")
    required = {s.client for s in slots}
    for c in clients:
        v = clients[c]
        must(
            isinstance(v, dict) and set(v) == {"requested", "returned", "reserve_cny"},
            "Unexpected client fields",
        )
        if c not in required and all(item is None for item in v.values()):
            continue
        for k in ("requested", "returned"):
            must(
                isinstance(v[k], str)
                and re.fullmatch(r"[\w.:/-]+", v[k])
                and not v[k].startswith("sk-"),
                "Missing requested or returned model for " + c,
            )
        must(
            money(v["reserve_cny"]) <= money(config["api_limit_cny"]),
            "One request reserve exceeds total allowance",
        )
    return slots


def verify(track):
    if track == "same":
        same.verify()
    else:
        cross.inventory()
    from bbob_crossgroup.metrics import grid

    grid()


def source_id():
    files = [
        ROOT / "BBOB_UNITS.csv",
        ROOT / "transfer/index/bbob.csv",
        ROOT / "protocols/bbob/run.py",
        ROOT / "protocols/bbob/solver_bridge.py",
        ROOT / "protocols/bbob/requirements.txt",
        ROOT / "preflight/raw_coco.py",
        ROOT / "bbob_runner/runtime/package-lock.json",
        ROOT / "protocols/bbob/index_cache.py",
        ROOT / "transfer_review/checks/common.py",
        ROOT / "transfer_review/plan.py",
    ]
    for part in ("bbob_runner", "bbob_same", "bbob_crossgroup"):
        files += [p for p in (ROOT / part).iterdir() if p.suffix in (".py", ".json", ".mjs")]
    return sha({p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in files})


def read_key(path):
    p = Path(path)
    must(
        p.is_file()
        and not p.is_symlink()
        and p.stat().st_uid == os.getuid()
        and stat.S_IMODE(p.stat().st_mode) in (0o400, 0o600),
        "Use an owner-only credentials file outside the repository",
    )
    lines = p.read_text(encoding="utf-8").strip().splitlines()
    must(
        len(lines) == 2
        and lines[0].rstrip("/") == "https://www.dmxapi.cn/v1"
        and re.fullmatch(r"sk-[A-Za-z0-9_-]+", lines[1]),
        "Wrong gateway or key file format",
    )
    return lines[1]


def seed_for(seed, *parts):
    return int(sha([seed, *parts])[:8], 16)


@dataclass
class Run:
    track: str
    root: Path
    cache: Path
    config: dict
    slots: list[Any]
    identity: str
    environment: str

    @property
    def spec(self):
        return STUDIES[self.track]

    @property
    def arms(self):
        return self.spec.ARMS

    @property
    def id(self):
        return self.root.name + "-" + self.identity[:12]

    @property
    def seed(self):
        return self.config["paired_seed"]

    def seed_for(self, slot, phase, case):
        # Paired across conditions. Repetitions have distinct seeds.
        return seed_for(self.seed, self.track, slot.repeat, slot.unit.key, phase, case)

    def folder(self, slot):
        return self.root / "slots" / slot.key

    def model(self, slot):
        return self.config["clients"][slot.client]["returned"]

    @cached_property
    def starts(self):
        manifest = load(self.root / "run.json")
        result = {}
        for rep in {s.repeat for s in self.slots}:
            data = load(self.root / "openings" / f"{rep}.json")
            must(sha(data) == manifest["openings"][str(rep)], "Opening plan changed")
            result[rep] = data
        return result

    def opening(self, slot, case):
        return self.starts[slot.repeat][case]


def prepared(track, root, cache, *, check_source=True):
    root = Path(root).resolve()
    manifest = load(root / "run.json")
    cfg = manifest["config"]
    slots = validate(track, cfg)
    body = {k: v for k, v in manifest.items() if k != "approval"}
    must(sha(body) == manifest["approval"], "Run manifest changed")
    must(sha(str(root)) == manifest["root_id"], "This run belongs to a different directory")
    must(manifest["track"] == track and manifest["slots"] == [s.key for s in slots], "Wrong roster")
    if check_source:
        must(manifest["code"] == source_id(), "Restore the prepared source version before resuming")
    return Run(
        track,
        root,
        Path(cache).resolve(),
        cfg,
        slots,
        manifest["approval"],
        manifest["environment"],
    )
