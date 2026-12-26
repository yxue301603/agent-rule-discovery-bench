"""Shared orchestration. Each run freezes the entire requested roster before its first Test FE."""

from __future__ import annotations

import time

from bbob_crossgroup import records
from bbob_crossgroup.handoff import Input, snapshot

from .gateway import Budget
from .materials import digest, projections
from .native import visible_id
from .recovery import abort_reason, commit, immutable, state_at
from .session import Session, initial
from .store import Failed, load, must, now, pack, sha, write
from .tasks import prompt, question, role


def failure(state, reason):
    return {**state, "turn": state["turn"] + 1, "reason": reason, "status": "missing"}


class Driver:
    def __init__(self, run, client, trials, ledger):
        self.run, self.client, self.trials, self.ledger = run, client, trials, ledger
        self.blobs = trials.blobs
        self.deadline = trials.deadline

    def turn(self, session, folder, state):
        """A durable response can be used after a crash. Do not repeat a side effect."""
        run = self.run
        slot = session.slot
        n = state["turn"] + 1
        d = folder / "turns" / f"{n:06d}"
        if (d / "committed.json").exists():
            saved = load(d / "committed.json")
            must(
                saved["before"] == sha(state) and saved["after"] == sha(saved["state"]),
                "Checkpoint chain changed",
            )
            return commit(folder, d, state, saved["state"])
        self.deadline.check()
        if (d / "missing.json").exists():
            return commit(folder, d, state, failure(state, load(d / "missing.json")["reason"]))
        if (d / "applying.json").exists():
            msg = "Interrupted tool action. Result and spent evaluations may be incomplete."
            return commit(folder, d, state, failure(state, abort_reason(run, d, msg)))
        context = {
            "turn_id": f"{state['kind']}/{n}",
            "stage": role(state),
            "session": state["kind"],
        }
        text = prompt(run.track, slot, state)
        message = dict(
            context,
            prompt=self.blobs.put(text.encode()),
            workspace=digest(state["files"]),
            before=sha(state),
        )
        immutable(d / "request.json", message)
        result = d / "answer.json"
        if not result.exists():
            try:
                if self.ledger.started(slot, context["turn_id"]):
                    raise Failed("Interrupted CLI turn with at least one reserved request")
                before = time.monotonic()
                answer = self.client.ask(
                    slot, context, text, self.blobs.materialize(state["files"])
                )
                write(
                    result,
                    {
                        "answer": self.blobs.put(answer.encode()),
                        "received": now(),
                        "seconds": time.monotonic() - before,
                    },
                )
            except Budget:
                # An unsent first request may proceed later once outstanding bills are reconciled.
                # A partially sent multi-request turn cannot be regenerated.
                raise
            except Failed as exc:
                return commit(folder, d, state, failure(state, abort_reason(run, d, str(exc))))
        answer = self.blobs.get(load(result)["answer"]).decode()
        self.deadline.check()
        write(d / "applying.json", {"time": now()})
        started = time.monotonic()
        new = session.step(state, answer, d)
        write(
            d / "event.json",
            {
                "status": new["status"],
                "turn": n,
                "stage": context["stage"],
                "feedback": new["feedback"],
                "finished": now(),
                "tool_seconds": time.monotonic() - started,
            },
        )
        return commit(folder, d, state, new)

    def agent(self, slot, kind, files):
        folder = self.run.folder(slot) / kind
        session = Session(self.run, slot, self.trials)
        state = state_at(folder, initial(self.run, slot, kind, files))
        while state["status"] == "active":
            state = self.turn(session, folder, state)
        return state

    def freeze_slot(self, slot):
        run = self.run
        home = run.folder(slot)
        train = self.agent(slot, "train", {})
        transfer = projections(run, self.blobs, train)
        immutable(home / "transfer.json", transfer)
        plans = {}
        for arm in run.arms:
            files = transfer["inputs"][arm]
            state = self.agent(slot, arm, files)
            if state["status"] == "missing":
                plans[arm] = {"missing": state["reason"]}
                continue
            must(
                state["status"] == "submitted" and files is not None, "Invalid program registration"
            )
            submit = state["submission"]
            text = question(run.track, "test", slot.unit.dimension)
            if run.track == "cross":
                inp = Input(text, snapshot(self.blobs.materialize(files)))
                binding = records.bind(
                    slot.key, run.model(slot), arm, inp, submit["program"], run.id, run.environment
                )
            else:
                binding = {
                    "protocol": run.spec.PROTOCOL,
                    "run": run.id,
                    "slot": slot.key,
                    "model": run.model(slot),
                    "arm": arm,
                    "prompt": sha(text.encode()),
                    "environment": run.environment,
                    "method": digest(files),
                    "program": submit["program"],
                }
            plans[arm] = {"binding": binding, "submission": submit}
        data = {
            "identity": run.identity,
            "slot": slot.key,
            "train": sha(train),
            "transfer": sha(transfer),
            "plans": plans,
        }
        immutable(home / "registration.json", data)
        return sha(data)

    def freeze(self):
        p = self.run.root / "seal.json"
        if not p.exists():
            digests = {}
            for slot in self.run.slots:
                reg = self.run.folder(slot) / "registration.json"
                digests[slot.key] = sha(load(reg)) if reg.exists() else self.freeze_slot(slot)
            write(p, {"run": self.run.identity, "registered": digests, "time": now()})
        seal = load(p)
        must(
            seal["run"] == self.run.identity
            and set(seal["registered"]) == {s.key for s in self.run.slots},
            "Incomplete campaign seal",
        )
        for slot in self.run.slots:
            self.registration(slot, seal)
        return seal

    def registration(self, slot, seal):
        root = self.run.folder(slot)
        reg = load(root / "registration.json")
        must(
            sha(reg) == seal["registered"][slot.key]
            and reg["identity"] == self.run.identity
            and reg["slot"] == slot.key
            and set(reg["plans"]) == set(self.run.arms),
            "Program registry changed",
        )
        st = load(root / "train" / "state.json")["state"]
        must(
            sha(st) == reg["train"] and sha(load(root / "transfer.json")) == reg["transfer"],
            "Training checkpoint or handoff changed",
        )
        return reg

    def test(self, slot, arm, case, plan):
        run = self.run
        home = run.folder(slot) / "test" / arm / case
        used = 0
        if "missing" in plan:
            reason = plan["missing"]
        else:
            sub = plan["submission"]

            def call(mark=None):
                return self.trials.trial(
                    slot, "test", case, home, sub["files"], sub["name"], sub["program"], mark=mark
                )

            try:
                native = call()
            except Failed as exc:
                native = call(mark=abort_reason(run, home, str(exc)))
            if native["status"] == "scored":
                must(
                    native["opening"] == visible_id(run.opening(slot, case)["opening"])
                    and native["seed"] == run.seed_for(slot, "test", case),
                    "Trial does not match prepared inputs",
                )
                if run.track == "cross":
                    return records.completed(plan["binding"], native)
                return {
                    **plan["binding"],
                    "part": "test",
                    "case": case,
                    "status": "scored",
                    **{k: native[k] for k in ("seed", "opening", "metrics")},
                }
            reason, used = native["reason"], native["used_fe"]
            if not (home / "missing.json").exists():
                abort_reason(run, home, reason)
        if run.track == "cross":
            return records.missing(
                slot.key, run.model(slot), arm, case, run.id, reason, used_fe=used
            )
        return {
            "protocol": run.spec.PROTOCOL,
            "run": run.id,
            "slot": slot.key,
            "model": run.model(slot),
            "arm": arm,
            "case": case,
            "part": "test",
            "status": "missing",
            "reason": reason,
            "used_fe": used,
        }

    def execute(self):
        run = self.run
        must(not (run.root / "paused.json").exists(), "Resolve the paused item first")
        seal = self.freeze()
        receipts = []
        for slot in run.slots:
            plans = self.registration(slot, seal)["plans"]
            for arm in run.arms:
                for case in slot.unit.cases("test"):
                    row = self.test(slot, arm, case, plans[arm])
                    immutable(run.folder(slot) / "test" / arm / case / "receipt.json", row)
                    receipts.append(pack(row) + b"\n")
        raw = b"".join(receipts)
        path = run.root / "receipts.jsonl"
        if path.exists():
            must(sha(path.read_bytes()) == sha(raw), "Committed receipts differ")
        else:
            write(path, raw)
        immutable(
            run.root / "complete.json",
            {"run": run.identity, "seal": sha(seal), "receipts": sha(raw), "rows": len(receipts)},
        )
        return path
