"""Small host-side ledger. Does not execute code, choose a strategy or contact a service."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
import json
import unicodedata

from .design import ARMS, BY_SLOT, require
from .metrics import dev_feedback
from .prompts import solve


def _digest(items):
    return sha256(
        json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def snapshot(files):
    """Freeze the actual submitted bytes, without imposing a method vocabulary."""
    items = []
    paths = set()
    for name, content in files.items():
        require(
            isinstance(name, str) and "\\" not in name and "\0" not in name,
            "Expected a relative file name",
        )
        p = PurePosixPath(name)
        require(
            p.parts
            and not p.is_absolute()
            and ".." not in p.parts
            and p.as_posix() == name
            and isinstance(content, bytes),
            "Only relative regular-file bytes may enter the package",
        )
        key = PurePosixPath(unicodedata.normalize("NFC", name).casefold())
        require(
            key not in paths
            and all(v not in paths for v in key.parents)
            and all(key not in v.parents for v in paths),
            "Ambiguous package path",
        )
        paths.add(key)
        items.append((name, content))
    return tuple(sorted(items))


def package_id(files):
    return _digest([(n, sha256(content).hexdigest()) for n, content in files])


@dataclass(frozen=True)
class Choice:
    version: str
    package: str
    files: tuple[tuple[str, bytes], ...]


@dataclass(frozen=True)
class Input:
    """The only payload to place in a fresh agent workspace."""

    prompt: str
    files: tuple[tuple[str, bytes], ...]

    def write_materials(self, directory):
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=False)
        for name, content in self.files:
            out = root / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as f:
                f.write(content)


def independent(slot):
    # Always available, including when training or handoff failed.
    return Input(solve(BY_SLOT[slot].unit.dimension), ())


class Training:
    """One ledger per registered slot. The host persists events and snapshots privately.

    Use a single writer for a ledger. A host running parallel tools should serialize
    accounting decisions. This places no restriction on the trainer's search order.
    """

    def __init__(self, slot, model):
        self.slot = BY_SLOT[slot]
        require(isinstance(model, str) and model.strip(), "Missing actual model")
        self.model = model
        self.events = []
        self._fit = Counter()
        self._versions = {}
        self._pending = {}
        self._dev_number = 0
        self._selected = None
        self._review = {}
        self._sealed = False

    def _record(self, kind, **items):
        self.events.append(
            {
                "slot": self.slot.key,
                "model": self.model,
                "event": len(self.events) + 1,
                "kind": kind,
                **items,
            }
        )

    def _active(self):
        require(self._versions and not self._sealed, "Need an open post-prior training session")

    def _save(self, files):
        bundle = snapshot(files)
        version = f"v{len(self._versions)}"
        choice = Choice(version, package_id(bundle), bundle)
        self._versions[version] = choice
        self._record(
            "prior" if version == "v0" else "saved",
            version=version,
            package=choice.package,
            present=bool(bundle),
        )
        return choice

    def prior(self, files):
        """Call before showing the first Fit opening or any Dev result.
        An empty submission documents a missing M0, never substitute M1.
        """
        require(not self._versions and not self._sealed, "Prior is write-once")
        return self._save(files)

    def save(self, files):
        self._active()
        return self._save(files)

    def remaining(self, case):
        self._active()
        require(case in self.slot.unit.cases("fit"), "Only this slot's Fit cases")
        return self.slot.unit.cap - self._fit[case]

    def observed(self, case, q, ref):
        """Record one ACTUAL native Fit evaluation. Never count model calls here.

        Check remaining before invoking the engine. Keep the same native counter
        when reopening a case. The reference points into the private trace.
        """
        require(
            self.remaining(case) > 0 and type(q) is int and q == self._fit[case] + 1,
            "Fit limit, duplicate, reset or gap",
        )
        self._fit[case] += 1
        self._record("observed", case=case, q=q, ref=ref)

    def request(self, version, program):
        self._active()
        require(
            version in self._versions and isinstance(program, str) and program,
            "Unknown method or missing program digest",
        )
        self._dev_number += 1
        n = self._dev_number
        self._pending[n] = (version, program)
        self._record("dev_requested", request=n, version=version, program=program)
        return n

    def complete(self, request, rows):
        self._active()
        version, program = self._pending[request]
        rows = list(rows)
        require(all(r["program"] == program for r in rows), "Wrong program")
        feedback = dev_feedback(self.slot.unit, rows)
        self._record(
            "dev_complete",
            request=request,
            version=version,
            used_fe=sum(r["metrics"]["calls"] for r in rows),
            rates=dict(feedback["rates"]),
        )
        del self._pending[request]
        return feedback

    def failed(self, request, used_fe, private_reason):
        self._active()
        version, _ = self._pending[request]
        require(
            used_fe is None
            or (
                type(used_fe) is int
                and 0 <= used_fe <= len(self.slot.unit.cases("dev")) * self.slot.unit.cap
            ),
            "Invalid Dev usage",
        )
        self._record(
            "dev_failed", request=request, version=version, used_fe=used_fe, reason=private_reason
        )
        del self._pending[request]
        return {"status": "failed"}

    def choose(self, version):
        """Trainer's choice, including v0 or a version that never used Dev."""
        self._active()
        require(not self._pending, "Account for all Dev attempts before closing")
        require(version is None or version in self._versions, "Unknown version")
        self._selected = version
        self._sealed = True
        self._record(
            "freeze",
            selected=version,
            fit_fe=sum(self._fit.values()),
            dev_requests=self._dev_number,
        )

    def _choice(self, arm):
        require(self._sealed and arm in ("M0", "M1"), "Not a frozen method arm")
        return self._versions.get("v0" if arm == "M0" else self._selected)

    def review(self, arm, *, accepted, reference):
        """Optional provenance record, including after scoring. Never edits a package.

        Enforce credential, file and private-data isolation at the host boundary.
        Do not require a pre-test verdict about the method's scientific value.
        """
        item = self._choice(arm)
        require(
            type(accepted) is bool and reference and arm not in self._review,
            "Require one explicit review decision",
        )
        require(not accepted or (item and item.files), "Cannot pass an absent method")
        self._review[arm] = accepted
        self._record(
            "review",
            arm=arm,
            package=item.package if item else None,
            accepted=accepted,
            reference=reference,
        )

    def test_input(self, arm):
        require(arm in ARMS, "Unexpected condition")
        if arm == "A":
            return independent(self.slot.key)
        item = self._choice(arm)
        require(item and item.files, "No method delivered")
        return Input(solve(self.slot.unit.dimension), item.files)
