"""The host owns COCO. Participants see only the documented opening and callback results."""

from __future__ import annotations

import math
from contextlib import chdir, contextmanager
from pathlib import Path

from protocols.bbob.run import INSTANCES, PROBLEMS, YEAR
from protocols.bbob.solver_bridge import public_input, vector

from .config import seed_for
from .store import Failed, must, sha


def name_of(problem):
    f, d, i = map(int, problem.id_triple)
    return f"f{f:02d}/d{d}/i{i}"


def start(problem, index):
    position = vector(problem.initial_solution_proposal(index), problem.dimension)
    data = {"public": public_input(problem), "x0": position, "budget": 100 * problem.dimension}
    must(not problem.evaluations, "Unexpected function call during opening")
    return data


def proposals(slots, paired_seed, repeat):
    """Use the complete native proposal order, without evaluating a function."""
    import cocoex
    import numpy as np

    selected = {
        case
        for s in slots
        if s.repeat == repeat
        for phase in ("fit", "dev", "test")
        for case in s.unit.cases(phase)
    }
    original = np.random.get_state()
    suite = cocoex.Suite("bbob", YEAR, "")
    result = {}
    seen = set()
    try:
        np.random.seed(seed_for(paired_seed, "start", repeat))
        for pos, problem in enumerate(suite):
            key = name_of(problem)
            triple = tuple(map(int, problem.id_triple))
            must(triple in PROBLEMS and triple not in seen, "Unexpected native roster")
            seen.add(triple)
            opening = start(problem, INSTANCES.index(triple[-1]))
            if key in selected:
                result[key] = {"pos": pos, "opening": opening}
        must(seen == PROBLEMS and set(result) == selected, "Incomplete native roster")
        return result
    finally:
        suite.free()
        np.random.set_state(original)


def coordinates(point, d):
    if type(point) is not list:
        raise Failed("Expected a list of real coordinates")
    try:
        return vector(point, d)
    except (TypeError, ValueError, OverflowError):
        raise Failed("Expected a finite vector of length D") from None


class Callback:
    """Total FE is never participant-controlled. A new Fit process retains the same count."""

    def __init__(self, problem, opening, used, hit, take, path):
        self.problem = problem
        self.limit = opening["budget"]
        self.used = used
        self.calls = 0
        self.hit = hit
        self.first_hit = None
        self.take = take
        self.path = path
        self.visible = {**opening, "used": used, "hit": hit, "stop_at": used + take}
        must(0 <= used < self.limit and 0 < take <= self.limit - used, "No queries available")

    def __call__(self, x):
        if self.calls >= self.take:
            return {"stop": True}
        p = self.problem
        xs = coordinates(x, p.dimension)
        if self.calls == 0 and self.path is not None:
            with chdir(self.path):
                y = float(p(xs))
        else:
            y = float(p(xs))
        self.calls += 1
        must(
            p.evaluations == self.calls and self.used + self.calls <= self.limit,
            "Native count mismatch",
        )
        if not math.isfinite(y):
            raise Failed("Nonfinite response at requested point")
        if p.final_target_hit and not self.hit:
            self.first_hit = self.used + self.calls
            self.hit = True
        return {"y": y, "evaluations": self.used + self.calls, "final_target_hit": self.hit}

    def metrics(self, key):
        must(self.calls > 0 and not self.used and self.path is not None, "Invalid scored trial")
        return {
            "calls": self.calls,
            "limit": self.limit,
            "first_hit": self.first_hit,
            "crossings": crossings(self.path, key, self.calls, self.first_hit),
        }


@contextmanager
def problem_handle(suite, key, entry, path, used=0, hit=False, take=None):
    import cocoex

    p = suite.get_problem(entry["pos"])
    observer = None
    try:
        opening = entry["opening"]
        must(
            name_of(p) == key
            and not p.evaluations
            and opening["public"] == public_input(p)
            and opening["budget"] == 100 * p.dimension,
            "Problem identity or opening mismatch",
        )
        if path is not None:
            path = Path(path).resolve()
            must(
                not (path / "exdata").exists() and used == 0 and not hit,
                "Observer cannot be reused",
            )
            with chdir(path):
                observer = cocoex.Observer(
                    "bbob", "result_folder: native algorithm_name: submission"
                )
                p.observe_with(observer)
        q = Callback(
            p, opening, used, hit, opening["budget"] - used if take is None else take, path
        )
        yield q
        must(
            q.calls == p.evaluations and (not p.final_target_hit or q.hit), "Native trial mismatch"
        )
    finally:
        if path is None:
            p.free()
        else:
            with chdir(path):
                p.free()
                del observer


def crossings(path, key, calls, first_hit):
    from preflight.raw_coco import blocks

    f, d, i = [int(x[1:]) for x in key.split("/")]
    root = path / "exdata/native"
    base = f"data_f{f}/bbobexp_f{f}_DIM{d}.dat"
    lines = (root / f"bbobexp_f{f}.info").read_text().splitlines()
    rows = [s for s in lines if s.startswith("data_")]
    must(
        len(rows) == 1 and rows[0].startswith(base + f", {i}:{calls}|"),
        "Wrong native trial or FE count",
    )
    trials = blocks(root / base)
    must(
        len(trials) == 1
        and trials[0]
        and trials[0][0][0] == 1
        and all(1 <= q <= calls for q, gap in trials[0]),
        "Bad native observer record",
    )
    events = trials[0]
    must(
        first_hit == next((q for q, g in events if g <= 1e-8), None), "Native final target mismatch"
    )
    return [list(row) for row in events]


class Native:
    def __init__(self, run):
        import cocoex

        self.run = run
        self.suite = cocoex.Suite("bbob", YEAR, "")

    def close(self):
        self.suite.free()

    def case(self, slot, part, case, path, **state):
        must(case in slot.unit.cases(part), "Case outside this partition")
        must((part == "fit") == (path is None), "Only Dev and Test generate observer records")
        return problem_handle(self.suite, case, self.run.opening(slot, case), path, **state)


def visible_id(opening):
    return sha({k: opening[k] for k in ("public", "x0", "budget")})
