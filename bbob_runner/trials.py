"""A single budgeted Fit transaction or an immutable Dev/Test execution."""

from __future__ import annotations

import os
from contextlib import contextmanager
from time import monotonic

from bbob_crossgroup.metrics import reduce_case

from .containers import program_id
from .native import coordinates, visible_id
from .store import Failed, Invalid, load, must, now, pack, sha, write


@contextmanager
def trace(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "trace.jsonl").open("xb") as handle:
        origin = monotonic()

        def log(event):
            handle.write(pack({**event, "seconds": monotonic() - origin}) + b"\n")
            handle.flush()

        try:
            yield log
        finally:
            os.fsync(handle.fileno())


class Trials:
    def __init__(self, run, blobs, engine, solver, deadline):
        self.run, self.blobs, self.engine, self.solver, self.deadline = (
            run,
            blobs,
            engine,
            solver,
            deadline,
        )

    def executable(self, files, name):
        if not isinstance(name, str) or name not in files:
            raise Invalid("program 应为已保存的求解程序路径。")
        data = self.blobs.materialize(files)
        return data[name], data

    def check(self, slot, files, name, path):
        """Non-scoring interface only. Never call a real objective for validation."""
        source, view = self.executable(files, name)
        d = slot.unit.dimension
        public = {
            "dimension": d,
            "lower_bounds": [-5.0] * d,
            "upper_bounds": [5.0] * d,
            "initial_solution": [0.0] * d,
            "number_of_objectives": 1,
            "number_of_constraints": 0,
        }
        opening = {"public": public, "x0": [1.0] * d, "budget": slot.unit.cap}
        count = 0

        def dummy(point):
            nonlocal count
            if count >= slot.unit.cap:
                return {"stop": True}
            count += 1
            y = sum(v * v for v in coordinates(point, d))
            return {"y": y, "evaluations": count, "final_target_hit": False}

        with trace(path / "interface") as log:
            result = self.solver.execute(
                source, view, opening, self.run.seed_for(slot, "check", "public"), dummy, log
            )
        if not 0 < result["calls"] == count <= slot.unit.cap:
            raise Failed("Program did not use the callback")
        return program_id(source, view)

    def analysis(self, slot, files, name, path):
        source, view = self.executable(files, name)
        with trace(path / "analysis") as log:
            return self.solver.execute(
                source,
                view,
                {},
                self.run.seed_for(slot, "analysis", "public"),
                None,
                log,
                analysis=True,
            )

    def fit(self, slot, case, path, used, hit, take, *, points=None, files=None, name=None):
        source, view = self.executable(files, name) if points is None else (None, None)
        obs = []
        failure = None
        info = {
            "case": case,
            "part": "fit",
            "before": used,
            "requested": take,
            "start": now(),
            "opening": visible_id(self.run.opening(slot, case)["opening"]),
            "program": program_id(source, view) if source is not None else None,
        }
        write(path / "started.json", info)
        with (
            trace(path) as log,
            self.engine.case(slot, "fit", case, None, used=used, hit=hit, take=take) as problem,
        ):

            def evaluate(x):
                self.deadline.check()
                reply = problem(x)
                if not reply.get("stop"):
                    must(reply["evaluations"] == used + len(obs) + 1, "Unpaired Fit counter")
                    obs.append({"point": x, "feedback": reply})
                return reply

            try:
                if points is None:
                    self.solver.execute(
                        source,
                        view,
                        problem.visible,
                        self.run.seed_for(slot, "fit", case),
                        evaluate,
                        log,
                    )
                else:
                    for x in points[:take]:
                        log({"before": used + len(obs) + 1, "action": x})
                        reply = evaluate(x)
                        log({"after": used + len(obs), "feedback": reply})
            except Failed as err:
                failure = str(err)
        must(problem.calls >= len(obs) and problem.calls <= take, "Fit counter exceeded")
        if problem.calls != len(obs):
            # A non-finite native evaluation consumes an FE even without a numeric reply.
            must(problem.calls == len(obs) + 1 and failure, "Unresolved Fit feedback")
        data = dict(
            **info,
            status="failed" if failure else "complete",
            reason=failure,
            calls=problem.calls,
            hit=problem.hit,
            finished=now(),
            trace=sha((path / "trace.jsonl").read_bytes()),
        )
        write(path / "native.json", data)
        return data, obs

    def trial(self, slot, part, case, folder, files, name, program, *, mark=None):
        """At most one invocation per journal. An interrupted trial cannot spend FE twice."""
        must(part in ("dev", "test") and case in slot.unit.cases(part), "Wrong trial identity")
        self.deadline.check()
        opening = self.run.opening(slot, case)["opening"]
        seed = self.run.seed_for(slot, part, case)
        identity = {
            "slot": slot.key,
            "case": case,
            "part": part,
            "program": program,
            "seed": seed,
            "opening": visible_id(opening),
            "environment": self.run.environment,
        }
        start = folder / "started.json"
        end = folder / "native.json"
        if start.exists():
            saved = load(start)
            must(
                all(saved[k] == v for k, v in identity.items()),
                "Trial plan changed during recovery",
            )
            if end.exists():
                row = load(end)
                must(all(row[k] == v for k, v in identity.items()), "Trial evidence changed")
                if row.get("trace") is not None:
                    must(
                        row["trace"] == sha((folder / "trace.jsonl").read_bytes()),
                        "Trial trace changed",
                    )
                if row["status"] == "scored":
                    reduce_case(slot.unit, part, row)
                return row
            if mark is None:
                raise Failed("Interrupted trial without a complete native receipt")
            row = dict(**saved, status="missing", reason=mark, used_fe=None, finished=now())
            write(end, row)
            return row
        source, view = self.executable(files, name)
        must(program_id(source, view) == program, "Submitted program or attachments changed")
        row = dict(**identity, started=now())
        write(start, row)
        q = None
        try:
            with trace(folder) as log, self.engine.case(slot, part, case, folder) as q:
                must(visible_id(q.visible) == identity["opening"], "Native opening differs")
                self.solver.execute(source, view, q.visible, seed, q, log)
            row.update(status="scored", metrics=q.metrics(case))
            reduce_case(slot.unit, part, row)
        except Failed as exc:
            row.update(status="missing", reason=str(exc), used_fe=q.calls if q else None)
        row.update(finished=now(), trace=sha((folder / "trace.jsonl").read_bytes()))
        write(end, row)
        return row
