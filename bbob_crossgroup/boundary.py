"""Host-only connection points for a future runner. No native engine or client is started here.

Never give a participant a Python object from this module. A separate host exposes
only the returned JSON values through the already isolated command transport.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math

from .design import ARMS, require
from .handoff import Training
from .records import bind, completed, missing, text


_PUBLIC = (
    "dimension",
    "number_of_objectives",
    "number_of_constraints",
    "start",
    "initial_solution",
    "lower_bounds",
    "upper_bounds",
    "budget",
)


def _vector(xs, n):
    require(
        isinstance(xs, (tuple, list))
        and len(xs) == n
        and all(type(x) in (int, float) and math.isfinite(x) for x in xs),
        "Invalid vector",
    )
    return list(xs)


class FitChannel:
    """Opaque, persistent handles. Trusted host supplies one pre-existing native handle per case."""

    def __init__(self, training, aliases):
        self.training = training
        self.aliases = dict(aliases)
        allowed = training.slot.unit.cases("fit")
        require(
            len(self.aliases) == len(allowed)
            and set(self.aliases.values()) == set(allowed)
            and all(text(a) and a not in allowed for a in self.aliases),
            "Invalid alias map",
        )
        self._open = {}
        self._seen = {}
        self._history = {}
        self._uncertain = set()

    def opening(self, alias, obtain):
        """obtain(case) -> (native opening, evaluate, private trace ref per q).
        The native lease is host-owned and must remain valid across all batches.
        """
        case = self.aliases[alias]
        left = self.training.remaining(case)
        require(alias not in self._uncertain, "Unresolved native receipt")
        if alias not in self._open:
            require(left == self.training.slot.unit.cap, "Never reopen with a reset counter")
            spec, evaluate, trace = obtain(case)
            public = {k: deepcopy(spec[k]) for k in _PUBLIC}
            n = self.training.slot.unit.dimension
            require(
                public["dimension"] == n
                and public["budget"] == 100 * n
                and public["number_of_objectives"] == 1
                and public["number_of_constraints"] == 0,
                "Wrong opening",
            )
            for field in ("start", "initial_solution", "lower_bounds", "upper_bounds"):
                public[field] = _vector(public[field], n)
            self._open[alias] = public
            self._seen[alias] = evaluate, trace
            self._history[alias] = []
        return {**deepcopy(self._open[alias]), "remaining": left}

    def history(self, alias):
        """Read only already-obtained points and legal feedback from this training."""
        self.training.remaining(self.aliases[alias])
        return deepcopy(self._history[alias])

    def point(self, alias, point):
        case = self.aliases[alias]
        require(alias not in self._uncertain, "Unresolved native receipt")
        left = self.training.remaining(case)
        if not left:
            return {"stop": True}
        coords = _vector(point, self.training.slot.unit.dimension)
        evaluate, trace = self._seen[alias]
        # If a native tool fails after consuming an evaluation, never retry it
        # here or silently restore the budget. Reconcile against the native log.
        self._uncertain.add(alias)
        obs = evaluate(coords.copy())
        q = obs["evaluations"]
        require(
            type(obs["y"]) in (int, float)
            and math.isfinite(obs["y"])
            and type(obs["final_target_hit"]) is bool,
            "Invalid objective response",
        )
        self.training.observed(case, q, trace(q))
        public = {k: obs[k] for k in ("y", "evaluations", "final_target_hit")}
        self._history[alias].append({"point": coords, "feedback": public.copy()})
        self._uncertain.remove(alias)
        return public

    def batch(self, alias, points):
        """Each point is charged individually, even if the remaining batch fails."""
        out = []
        for x in points:
            if not self.training.remaining(self.aliases[alias]):
                break
            obs = self.point(alias, x)
            if "stop" in obs:
                break
            out.append(obs)
        return {"observations": out, "remaining": self.training.remaining(self.aliases[alias])}


@dataclass(frozen=True)
class Start:
    """The hash of the original opening and paired policy seed, supplied by the host."""

    opening: str
    seed: int


class Panel:
    """Bind all conditions before looking at outcomes. Only host receipts enter this class."""

    def __init__(self, training: Training, run, environment, starts):
        self.t, self.slot, self.starts = training, training.slot, dict(starts)
        self.run, self.environment = run, environment
        self._entries, self._received = {}, set()
        self._closed = False
        require(text(run) and text(environment), "Missing campaign or toolchain")
        require(
            set(self.starts) == set(self.slot.unit.cases("test"))
            and all(
                type(e) is Start and text(e.opening) and type(e.seed) is int
                for e in self.starts.values()
            ),
            "One original start per Test case",
        )

    def register(self, arm, actual_model, program=None, *, failure=None):
        require(
            not self._closed and arm in ARMS and arm not in self._entries,
            "Duplicate or late registration",
        )
        require(actual_model == self.t.model, "Unexpected model, do not pool results")
        if failure is not None:
            require(text(failure) and program is None, "Ambiguous failed submission")
            self._entries[arm] = failure
        else:
            materials = self.t.test_input(arm)
            self._entries[arm] = bind(
                self.slot.key, actual_model, arm, materials, program, self.run, self.environment
            )

    def freeze(self):
        require(
            not self._closed and set(self._entries) == set(ARMS),
            "Account for A, M0, M1 before unlocking scoring",
        )
        self._closed = True
        return deepcopy(self._entries)

    def _case(self, arm, case):
        require(
            self._closed
            and arm in self._entries
            and case in self.starts
            and (arm, case) not in self._received,
            "Invalid or duplicate receipt",
        )
        return self._entries[arm]

    def result(self, arm, native):
        case = native["case"]
        entry = self._case(arm, case)
        require(
            isinstance(entry, dict)
            and self.starts[case] == Start(native["opening"], native["seed"]),
            "Wrong original opening or seed",
        )
        receipt = completed(entry, native)
        self._received.add((arm, case))
        return receipt

    def absent(self, arm, case, reason=None, used_fe=None):
        entry = self._case(arm, case)
        receipt = missing(
            self.slot.key,
            self.t.model,
            arm,
            case,
            self.run,
            entry if isinstance(entry, str) else reason,
            used_fe=used_fe,
        )
        self._received.add((arm, case))
        return receipt

    def outstanding(self):
        return [
            (a, c)
            for a in ARMS
            for c in self.slot.unit.cases("test")
            if (a, c) not in self._received
        ]
