"""One host-controlled serial training history and its reviewed handoff.

This module provides accounting and projection, not a sandbox. File contents
and semantic review decisions are explicit inputs from the host. Code is never
executed here. An offline fixture cannot attest a real model or reviewer.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path

from transfer_review.checks.common import require
from transfer_review.review import (
    ROLES,
    Material,
    Scope,
    TrainingLog,
    encode,
    packet,
    payload,
    sha,
    text,
)

from .feedback import fields, validate
from .handoff import Review, check_claims, review_inventory
from .plan import DEV_MAX, INTERACTIVE, VIEWS, limits


@dataclass(frozen=True)
class View:
    prompt: bytes
    entries: tuple[tuple[str, bytes], ...]

    def inventory(self):
        return {
            "prompt": sha(self.prompt),
            "files": {key: {"sha256": sha(body), "bytes": len(body)} for key, body in self.entries},
        }

    def write(self, folder: Path):
        """Export only the neutral solve text and this view's reviewed files."""
        from transfer_review.review import label

        require(
            len(dict(self.entries)) == len(self.entries) and all(label(k) for k, _ in self.entries),
            "Invalid handoff inventory",
        )
        folder.mkdir(parents=True, exist_ok=False)
        (folder / "prompt.txt").write_bytes(self.prompt)
        material = folder / "materials"
        material.mkdir()
        for key, body in self.entries:
            (material / key).write_bytes(body)
        self.verify(folder)

    def verify(self, folder):
        prompt, files = folder / "prompt.txt", folder / "materials"
        require(
            not folder.is_symlink()
            and set(folder.iterdir()) == {prompt, files}
            and not files.is_symlink()
            and not prompt.is_symlink()
            and prompt.read_bytes() == self.prompt,
            "Unexpected workspace",
        )
        paths = list(files.iterdir())
        require(
            all(p.is_file() and not p.is_symlink() for p in paths)
            and {p.name: p.read_bytes() for p in paths} == dict(self.entries),
            "Wrong visible files",
        )


class Training:
    def __init__(self, scope: Scope, prior: bytes, common: bytes):
        require(scope.outer in (None, 1), "The v2 protocol uses a single original outer fold")
        payload(common)
        self.scope = scope
        self.common = common
        self.log = TrainingLog(scope, prior, reviewed_fields=frozenset(fields(scope.task)))
        self.prior = self.log.records[0].event_hash
        self.versions = {}
        self._claims = {}
        self._disclosure = None
        self.signatures = {}
        self.used = Counter()
        self.closed = set()
        self.submitted = []
        self.completed = []
        self.pending = None
        self.final = None
        self.notes = []
        self.reason = None
        self.skipped = None
        self.unavailable = {}
        # Opening Fit is not an observation or a requirement to spend queries.
        self.log.fit(stage="fit", evidence=b"fit-access-opened")
        self.support = {self.prior}

    def _active(self):
        require(self.reason is None, "Training closed")

    def fit(self, key, count, evidence, *, finished=False):
        """Record a contiguous fragment from one host-held native state.

        Pausing does not create a new environment. To review an old trace, read
        it from the host without creating a new event here.
        """
        self._active()
        caps = limits(self.scope.task, "fit")
        require(
            key in caps and key not in self.closed,
            "Unknown, held-out or finished Fit start",
        )
        require(type(count) is int and 0 < count <= caps[key] - self.used[key], "Fit budget")
        require(type(finished) is bool, "Completion flag")
        start = self.used[key]
        done = finished or start + count == caps[key]
        fact = {
            "key": key,
            "first": start + 1,
            "last": start + count,
            "closed": done,
            "evidence": payload(evidence),
        }
        event = self.log.fit(stage="fit", evidence=encode(fact))
        self.notes.append(dict(event=event, **fact))
        self.support.add(event)
        self.used[key] += count
        if done:
            self.closed.add(key)
        return event

    def table(self, evidence):
        self._active()
        require(
            self.scope.task not in INTERACTIVE,
            "Interactive Fit requires per-start accounting",
        )
        event = self.log.fit(stage="fit", evidence=evidence)
        self.support.add(event)
        self.notes.append({"event": event, "evidence": sha(evidence)})
        return event

    def register(self, program, *, dependencies, changes, entries, self_check, claims=()):
        """A manifest and all transferable bytes are part of the version."""
        self._active()
        require(
            text(changes) and type(self_check) is bool,
            "Record changes and interface check",
        )
        meta = {
            "program": payload(program),
            "dependencies": payload(dependencies),
            "changes": changes,
            "self_check": self_check,
        }
        descriptions = check_claims(entries, claims)
        if descriptions:
            meta["claims"] = descriptions
        event = self.log.register(candidate=encode(meta), entries=entries)
        self.versions[event] = (dict(entries), self_check)
        self._claims[event] = claims
        self.signatures[event] = (sha(program), sha(dependencies))
        self.notes.append(dict(version=event, **meta, files={k: sha(v) for k, v in entries.items()}))
        return event

    def request(self, version, *, claim, prediction, counterexample):
        self._active()
        require(len(self.submitted) < DEV_MAX, "No Dev requests left")
        require(
            all(text(x) for x in (claim, prediction, counterexample)),
            "Dev pre-registration",
        )
        proposal = {"claim": claim, "prediction": prediction, "counterexample": counterexample}
        token = self.log.request_dev(version=version, prediction=encode(proposal))
        self.pending = (token, version)
        self.submitted.append(version)
        self.notes.append(dict(request=token, version=version, ordinal=len(self.submitted), **proposal))
        return token

    def receipt(self, token, summary, *, version, program_sha256, dependencies_sha256):
        require(
            self.pending == (token, version)
            and self.signatures[version] == (program_sha256, dependencies_sha256),
            "Reply for a different request, candidate or dependencies",
        )
        values = validate(self.scope.task, summary)
        event, disclosed = self.log.receive(request_id=token, stage="dev", native=values)
        self.completed.append(self.pending[1])
        self.notes.append(
            {
                "request": token,
                "version": version,
                "program": program_sha256,
                "dependencies": dependencies_sha256,
                "feedback": disclosed,
                "event": event,
            }
        )
        self.support.add(event)
        self.pending = None
        return event, dict(disclosed)

    def failed(self, token, technical_record):
        event = self.log.failure(request_id=token, technical_record=technical_record)
        self.notes.append({"request": token, "failure": sha(technical_record), "event": event})
        self.pending = None
        return {"status": "failed"}

    def revise(self, decision):
        self._active()
        event = self.log.revision(decision)
        self.notes.append({"revision": event, "decision": sha(decision)})
        return event

    def select(
        self, version, reason, *, reviews: dict[str, Review], unavailable=None, skipped_dev=None
    ):
        """Explicit selection only. No best-Dev or latest-version fallback."""
        require(
            self.reason is None and text(reason) and version in self.versions,
            "Select a registered version",
        )
        require(
            (self.submitted and skipped_dev is None) or (not self.submitted and text(skipped_dev)),
            "Record the reason for skipping Dev only when there were no submissions",
        )
        bodies, passed = self.versions[version]
        require(passed and set(reviews) == set(bodies), "Missing review or interface check")
        disclosure = review_inventory(self.scope.task, bodies, self._claims[version], reviews)
        blockers = dict(unavailable or {})
        require(
            set(blockers) <= {"P", "R", "H"} and all(text(v) for v in blockers.values()),
            "Review exceptions",
        )
        scope_id = self.scope.identity()
        parts = []
        for name, body in sorted(bodies.items()):
            check = reviews[name]
            require(check.version == version, "Review is for another registered version")
            require(set(check.basis) <= self.support, "Unknown evidence")
            parts.append(
                Material(
                    name,
                    check.role,
                    check.needs,
                    check.basis,
                    scope_id,
                    version,
                    sha(body),
                    check.record,
                    True,
                    body,
                )
            )
        decision = [reason, blockers, skipped_dev]
        if bodies:
            decision.append(disclosure)
        snap = self.log.freeze(
            version=version,
            selection_record=encode(decision),
            materials=tuple(parts),
        )
        if bodies:
            self._disclosure = disclosure
        self.final, self.reason, self.unavailable = snap, reason, blockers
        self.skipped = skipped_dev
        for view in ("P", "R", "H"):
            chosen = {m.key for m in parts if m.role in ROLES[view]}
            if any(not set(m.needs) <= chosen for m in parts if m.key in chosen):
                self.unavailable.setdefault(view, "unsatisfied_dependency")
        return snap

    def abort(self, reason):
        """Training failure preserves the independent program slot."""
        require(
            self.reason is None and self.pending is None and text(reason),
            "Cannot abort now",
        )
        self.unavailable = {v: "training_failed" for v in ("P", "R", "H")}
        self.reason = reason
        if not self.submitted:
            self.skipped = reason

    def project(self):
        require(self.reason is not None, "Training is not closed")
        views = {}
        for v in VIEWS:
            if v in self.unavailable:
                continue
            source = {} if v == "A" else {"host": self.log, "snapshot": self.final}
            views[v] = View(*packet(scope=self.scope, common=self.common, view=v, **source))
        if {"P", "R", "H"} <= views.keys():
            require(
                dict(views["H"].entries) == dict(views["P"].entries + views["R"].entries),
                "H must be the exact union",
            )
        return views

    def audit(self):
        views = self.project()
        version = self.final.version if self.final else None
        return {
            **({"disclosure": deepcopy(self._disclosure)} if self._disclosure else {}),
            "scope": asdict(self.scope),
            "events": [asdict(e) for e in self.log.records],
            "fit_used": dict(self.used),
            "dev_charged": len(self.submitted),
            "selected": version,
            "selection_reason": self.reason,
            "dev_skipped_reason": self.skipped,
            "material_reviews": [
                {k: v for k, v in asdict(m).items() if k != "content"}
                for m in (self.final.materials if self.final else ())
            ],
            "selected_dev_completed": version in self.completed,
            "snapshot": self.final.fingerprint() if self.final else None,
            "unavailable": dict(self.unavailable),
            "views": {k: v.inventory() for k, v in views.items()},
            "same_hp": views["H"] == views["P"] if {"H", "P"} <= views.keys() else None,
            "host_records": deepcopy(self.notes),
        }
