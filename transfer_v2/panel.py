"""Host records for freezing all planned programs before any evaluation.

No launch method. Submitted bytes are accountable by digest and kept by the
caller. The role of this module is to preserve the full denominator.
"""

from copy import deepcopy
from itertools import product

from transfer_review.checks.common import require
from transfer_review.review import (
    CLIENTS,
    REPEATS,
    TASKS,
    Scope,
    encode,
    payload,
    sha,
    text,
)

from .handoff import package
from .plan import VIEWS
from .training import Training, View


class Panel:
    """One task, all three systems and three independent training repeats."""

    def __init__(self, task, *, public_text, protocol):
        require(task in TASKS, "Task name")
        self.task = task
        self.prompt = payload(public_text)
        self.protocol = payload(protocol)
        self._units = {}
        self._sealed = None
        self.models = {}
        self.sources = set()
        self.orders = {}
        self.locked = False

    @property
    def units(self):
        """Never return writable references to frozen records."""
        return deepcopy(self._units)

    def attach(self, training: Training, *, access, panel, order, view_order):
        """Only previously recorded orders are accepted. No automatic RNG choice."""
        require(not self.locked, "Panel is closed")
        scope = training.scope
        require(
            isinstance(scope, Scope)
            and scope.task == self.task
            and sha(training.common) == self.prompt,
            "Different task or question",
        )
        require(scope.lineage not in self.sources, "Training lineage reused")
        slot = (scope.client, scope.repeat)
        require(slot not in self._units, "Unit already attached")
        require(len(view_order) == 4 and set(view_order) == set(VIEWS), "Handoff order")
        system = (scope.model, payload(access))
        require(self.models.get(scope.client, system) == system, "Model or access changed")
        origin = (payload(panel), payload(order))
        require(
            self.orders.get(scope.repeat, origin) == origin,
            "Different panel or order within repeat",
        )
        record = training.audit()
        entries = {
            arm: {"status": "unavailable", "reason": reason}
            for arm, reason in record["unavailable"].items()
        }
        self.sources.add(scope.lineage)
        self.models[scope.client] = system
        self.orders[scope.repeat] = origin
        self._units[slot] = {
            "training": record,
            "programs": entries,
            "view_order": tuple(view_order),
            "access": system[1],
            "native_panel": origin[0],
            "order": origin[1],
        }

    def _open(self, slot, view):
        require(not self.locked and slot in self._units and view in VIEWS, "Unknown or closed slot")
        unit = self._units[slot]
        require(view not in unit["programs"], "Slot already accounted for")
        return unit

    def absent(self, slot, view, reason):
        require(text(reason), "Explain missing program")
        self._open(slot, view)["programs"][view] = {"status": "missing", "reason": reason}

    def freeze(self, slot, view, *, program, dependencies, visible):
        unit = self._open(slot, view)
        reviewed = unit["training"]["views"][view]
        require(
            type(visible) is View and visible.inventory() == reviewed,
            "Program saw different handoff bytes",
        )
        submission = {
            "status": "frozen",
            "program": payload(program),
            "dependencies": payload(dependencies),
            "handoff": sha(encode(reviewed)),
            "package": sha(package(program, visible)),
        }

        frozen = sha(
            encode(
                [
                    self.task,
                    self.protocol,
                    self.prompt,
                    slot,
                    view,
                    unit["training"]["scope"],
                    unit["training"]["snapshot"],
                    unit["access"],
                    unit["native_panel"],
                    unit["order"],
                    submission,
                ]
            )
        )
        unit["programs"][view] = {**submission, "frozen_id": frozen}
        return frozen

    def bundle(self, slot, view, *, program, dependencies, visible):
        """Reconstruct the registered single-file callback, without launching it."""
        unit = self._units[slot]
        frozen = unit["programs"].get(view, {})
        require(
            frozen.get("status") == "frozen"
            and type(visible) is View
            and sha(encode(visible.inventory())) == frozen["handoff"]
            and payload(program) == frozen["program"]
            and payload(dependencies) == frozen["dependencies"],
            "Different program, inputs or dependencies",
        )
        body = package(program, visible)
        require(sha(body) == frozen["package"], "Different runnable package")
        return body

    def score_row(self, slot, *, unit, metric, direction, results):
        """Bind native aggregates to sealed submissions and distinct material hashes.

        Pass one receipt per frozen submission, including failed executions.
        Missing and unavailable submissions already have a host-side record.
        """
        require(self.locked and slot in self._units, "Seal the panel before scoring")
        record = self._units[slot]
        slots = record["programs"]
        require(
            set(results) == {k for k, v in slots.items() if v["status"] == "frozen"},
            "Expected a result for every frozen program",
        )
        row = {
            "task": self.task,
            "client": slot[0],
            "repeat": slot[1],
            "model": record["training"]["scope"]["model"],
            "unit": unit,
            "metric": metric,
            "direction": direction,
            "scores": {},
            "inputs": {},
            "panels": {},
            "frozen_ids": {},
            "missing": {},
        }
        for arm in VIEWS:
            receipt = results.get(arm, {})
            frozen = slots[arm]
            if arm in results:
                require(
                    receipt.get("frozen_id") == frozen["frozen_id"]
                    and receipt.get("panel") == record["native_panel"]
                    and receipt.get("unit") == unit
                    and receipt.get("metric") == metric
                    and receipt.get("direction") == direction
                    and "score" in receipt,
                    "Score is not for this program, panel, unit or metric",
                )
            row["inputs"][arm] = frozen.get("handoff")
            row["frozen_ids"][arm] = frozen.get("frozen_id")
            row["panels"][arm] = receipt.get("panel")
            row["scores"][arm] = receipt.get("score")
            if row["scores"][arm] is None:
                reason = receipt.get("reason", frozen.get("reason"))
                require(text(reason), "Explain an undefined score")
                row["missing"][arm] = reason
        return row

    def calibrate(self, slot, view, *, data, dev_predictions, frozen_id):
        """NAB post-freeze calibration never issues a training receipt."""
        require(not self.locked and self.task == "nab" and slot in self._units, "NAB calibration only")
        saved = self._units[slot]["programs"].get(view)
        require(
            saved
            and saved["status"] == "frozen"
            and "calibration" not in saved
            and saved["frozen_id"] == frozen_id,
            "Wrong or previously calibrated program",
        )
        from .nab import calibrate

        private, _ = calibrate(data, dev_predictions)
        require(private["vectors_sha256"] == sha(encode(dev_predictions)), "Calibration input changed")
        saved["calibration"] = {**private, "frozen_id": frozen_id}

    def seal(self):
        if self.locked:
            return deepcopy(self._sealed)
        require(set(self._units) == set(product(CLIENTS, REPEATS)), "Incomplete task roster")
        records = []
        for slot in sorted(self._units):
            rec = self._units[slot]
            require(set(rec["programs"]) == set(VIEWS), "Record missing programs explicitly")
            if self.task == "nab":
                require(
                    all(
                        p["status"] != "frozen" or "calibration" in p for p in rec["programs"].values()
                    ),
                    "Uncalibrated program",
                )
            records.append(deepcopy(rec))
        self.locked = True
        header = {
            "task": self.task,
            "prompt": self.prompt,
            "protocol": self.protocol,
            "units": records,
        }
        self._sealed = {"digest": sha(encode(header)), "record": header, "launch_enabled": False}
        return deepcopy(self._sealed)
