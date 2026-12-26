"""Test doubles only. Schedules are used as labels. No study objective, API or model is imported."""

from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from bbob_runner.campaign import prepare
from bbob_runner.config import STUDIES, prepared, template
from bbob_runner.containers import Deadline
from bbob_runner.driver import Driver
from bbob_runner.gateway import Ledger
from bbob_runner.native import Callback
from bbob_runner.store import Blobs, pack
from bbob_runner.trials import Trials

from .transport import LABELS

SOLVER = "def fmin(fun,x0):\n    print('before')\n    fun(x0)\n    return x0\n"
RULE = "def predict(x): return 1.23456\n"
PRIOR = "def work(): return 'original'\n"
CHANGE = "def work(): return 'changed'\n"


def config(track, clients=("dsh",), repetitions=(1,)):
    cfg = template(track)
    slots = [
        s.key
        for s in STUDIES[track].SLOTS
        if s.client in clients
        and s.repeat in repetitions
        and s.unit.dimension == 2
        and getattr(s.unit, "fold", getattr(s.unit, "function", None)) == 1
    ]
    cfg.update(
        slots=slots,
        paired_seed=453,
        api_limit_cny="10.00",
        budget_id="fixture",
        on_failure="missing",
        run_seconds="unlimited",
        worker_timeout_seconds=60,
        api_timeout_seconds=60,
    )
    for name in clients:
        cfg["clients"][name].update(
            requested=LABELS[name], returned=LABELS[name], reserve_cny="2.00"
        )
    return cfg


def fake_proposals(slots, seed, rep):
    result = {}
    for s in slots:
        if s.repeat != rep:
            continue
        d = s.unit.dimension
        public = {
            "dimension": d,
            "lower_bounds": [-5.0] * d,
            "upper_bounds": [5.0] * d,
            "initial_solution": [0.0] * d,
            "number_of_objectives": 1,
            "number_of_constraints": 0,
        }
        opening = {"public": public, "x0": [2.0] * d, "budget": 100 * d}
        for part in ("fit", "dev", "test"):
            for c in s.unit.cases(part):
                result[c] = {"pos": -1, "opening": opening}
    return result


def setup(base, track, cfg=None, cache=None):
    root = Path(base) / track
    cache = cache or Path(base) / "cache"
    with (
        patch("bbob_runner.campaign.inspect", return_value={"synthetic": True}),
        patch("bbob_runner.campaign.proposals", side_effect=fake_proposals),
    ):
        prepare(track, root, cache, cfg or config(track))
    return prepared(track, root, cache)


class ToyProblem:
    evaluations = 0
    final_target_hit = False

    def __init__(self, d):
        self.dimension = d

    def __call__(self, x):
        self.evaluations += 1
        return 10.0 + sum(abs(v) for v in x)


class ToyCallback(Callback):
    def metrics(self, key):
        return {
            "limit": self.limit,
            "calls": self.calls,
            "crossings": [[1, 20.0]],
            "first_hit": None,
        }


class ToyEngine:
    def __init__(self, run):
        self.run = run
        self.events = []

    @contextmanager
    def case(self, slot, part, case, path, used=0, hit=False, take=None):
        assert case in slot.unit.cases(part)
        if part == "test":
            assert (self.run.root / "seal.json").exists()
            assert all((self.run.folder(s) / "registration.json").exists() for s in self.run.slots)
        entry = self.run.opening(slot, case)
        assert entry["pos"] == -1
        self.events.append((slot.key, part, case, used))
        yield ToyCallback(
            ToyProblem(slot.unit.dimension),
            entry["opening"],
            used,
            hit,
            take or slot.unit.cap - used,
            path,
        )


class ToySolver:
    def execute(self, program, files, opening, seed, callback, log, *, analysis=False):
        if analysis:
            return {
                "notes": ["local output"],
                "exports": {"tool.bin": {"base64": "AAE="}},
                "calls": 0,
            }
        assert program == SOLVER.encode()
        log({"before": 1, "note": "before"})
        calls = 0
        for _ in range(2):
            log({"before": calls + 1, "action": opening["x0"]})
            response = callback(opening["x0"])
            if not response.get("stop"):
                calls += 1
            log({"after": calls, "feedback": response})
        return {"calls": calls}


def script(track, dev=3):
    prior = dict(
        op="prior",
        note="assumptions",
        files={"starter.py": PRIOR, "main.py": SOLVER},
        **({"method": ["starter.py"]} if track == "cross" else {}),
    )
    first = dict(
        op="save",
        files={
            "law.py": RULE,
            "copies.py": RULE,
            "starter.py": CHANGE,
            "utility.py": "pass\n",
            "memo": "keep|law_fragment",
        },
        program="main.py",
        **(
            {"method": ["law.py", "utility.py"]}
            if track == "cross"
            else {
                "rules": ["law.py", "starter.py"],
                "dependencies": ["utility.py"],
                "copies": ["memo"],
                "erase": {"memo": ["|law_fragment"]},
                "restore": {"starter.py": "v0"},
            }
        ),
    )
    return [
        prior,
        {"op": "fit", "id": "t1", "points": [[1, 2], [1, 2]]},
        {"op": "fit", "id": "t1", "program": "main.py", "take": 1},
        first,
        *[{"op": "dev", "version": "v1"} for _ in range(dev)],
        {"op": "select", "version": "v1"},
    ]


class Scripted:
    def __init__(self, run, actions=None):
        self.run = run
        self.actions = script(run.track) if actions is None else actions
        self.seen = {}

    def answer(self, context):
        if context["session"] == "train":
            return self.actions[int(context["turn_id"].split("/")[1]) - 1]
        return {"op": "submit", "program": "entry.py", "files": {"entry.py": SOLVER}}

    def ask(self, slot, context, prompt, files):
        assert slot.key not in prompt and "i106" not in prompt and "f01/d" not in prompt
        if context["stage"] == "test":
            self.seen[slot.key, context["session"]] = (prompt, files)
        return pack(self.answer(context)).decode()


@contextmanager
def driver(run, client=None, solver=None):
    clock = Deadline(None)
    trials = Trials(run, Blobs(run.root), ToyEngine(run), solver or ToySolver(), clock)
    ledger = Ledger(run)
    try:
        yield Driver(run, client or Scripted(run), trials, ledger)
    finally:
        ledger.close()
