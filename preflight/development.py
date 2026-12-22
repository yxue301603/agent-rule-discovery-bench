"""Run one reviewed Python submission on a complete Fit OR Dev partition.

This evaluation-side tool has no model, training loop, Test mode, assumed
training quota or automatic feedback channel. All raw logs stay with the host.
The candidate receives the public subset through a fresh offline container.
Use only with reviewed code. This is not a hostile-code sandbox.
"""

from __future__ import annotations
import argparse
from contextlib import chdir, contextmanager
import csv
from dataclasses import dataclass
import math
import os
from pathlib import Path
from statistics import fmean
from time import perf_counter

from protocols.agentic_bbo.run import family_contract
from protocols.bbob.solver_bridge import public_input, vector
from protocols.bbob.run import files_hash
from transfer_review.checks.common import REPO, require, publish, index, digest
from transfer_review.plan import read, verify
from transfer_review.review import encode, sha
from .bridge import CONTRACTS, program_io

TASKS = ("macro", "bbob")
PARTS = ("fit", "dev")
IMAGES = {"numeric": "python:3.13.7-slim-bookworm", "core": "python:3.11.18-slim-bookworm"}


@dataclass(frozen=True)
class Job:
    task: str
    part: str
    solver: Path
    destination: Path
    runtime: str
    starts: Path | None = None
    prediction: str | None = None

    def validate(self):
        require(self.task in TASKS and self.part in PARTS, "Choose a complete Fit or Dev partition")
        require(
            self.runtime in IMAGES and (self.runtime == "numeric" or self.task == "macro"),
            "For the current BBOB adapter, use the prepared scientific Python runtime",
        )
        require(
            self.solver.is_file() and not self.solver.is_symlink() and self.solver.suffix == ".py",
            "One regular reviewed Python source file required",
        )
        require(self.solver.read_bytes().strip(), "Empty program")
        require(
            (self.starts is not None) == (self.task == "bbob"), "Provide a recorded RNG file only for BBOB"
        )
        if self.starts:
            require(self.starts.is_file(), "Missing RNG file")
        if self.part == "dev":
            require(self.prediction and self.prediction.strip(), "State the expected change before Dev")
        require(not self.destination.exists(), "Use a new host-side directory")

    def register(self):
        self.validate()
        folder = self.destination.resolve()
        folder.mkdir(parents=True, exist_ok=False)
        program = folder / "submission.py"
        payload = self.solver.read_bytes()
        with program.open("xb") as fp:
            fp.write(payload)
        program.chmod(0o444)
        record = dict(
            task=self.task,
            part=self.part,
            program=sha(payload),
            proposal=self.prediction,
            runtime=self.runtime,
            image=IMAGES[self.runtime],
            runtime_description=digest(CONTRACTS / (self.runtime + ".txt")),
            recording=digest(CONTRACTS / "recording.txt"),
            interface=digest(CONTRACTS / (self.task + ".txt")),
            adapter=digest(CONTRACTS / "worker.py"),
            starts=digest(self.starts) if self.starts else None,
        )
        publish(record, folder / "registered.json")
        return program, record


@contextmanager
def channel(root, key, opening, runtime, cache, program):
    """Keep the public opening, per-query records and private diagnostics separate."""
    name = key.replace("/", "_")
    publish(opening, root / "openings" / (name + ".json"))
    for sub in ("diagnostics", "steps"):
        (root / sub).mkdir(exist_ok=True)
    deps = cache / "policy-linux/deps" if runtime == "numeric" else None
    with (
        (root / "diagnostics" / (name + ".log")).open("xb") as errors,
        (root / "steps" / (name + ".jsonl")).open("xb") as log,
        program_io(IMAGES[runtime], deps=deps, program=program, errors=errors) as (send, receive),
    ):
        send(opening)
        yield send, receive, log


def require_phase(task, part):
    require(task in TASKS and part in PARTS, "Unknown task or partition")
    result = {row["case_id"]: row for row in index(task) if row["part"] == part}
    require(
        len(result) == {"macro": {"fit": 10, "dev": 6}, "bbob": {"fit": 864, "dev": 576}}[task][part],
        "Wrong partition",
    )
    return result


def placement(cache, part, root, program, runtime):
    from transfer_review.checks.macro import backend

    manifest = require_phase("macro", part)
    source = (cache / "macro/upstream").resolve()
    cases = family_contract(source, "BBOPlace")
    bbo, _ = backend(source)
    from bbo.core import TrialSuggestion
    from bbo.experiments.tasks import PaperTask
    from bbo.experiments.scoring import score_losses
    from bbo.tasks.bboplace.local_service import BBOPlaceLocalBridge

    rows = []
    circuits = {}
    for row, anchor, prefix in cases:
        name, seed = row["task"], row["seed"]
        key = f"{name}/{seed}"
        if key not in manifest:
            continue
        doc = read(source / "bbo/experiments/assets/main" / (row["case_id"] + ".json"))
        fields = {k: doc[k] for k in ("visible_task_id", "short_task", "task_facts", "objective")}
        require(
            doc["visible_task_id"] == name
            and len(prefix) == row["initial"] == 50
            and int(manifest[key]["native_or_project_limit"]) == row["budget"] == 200,
            "Source panel",
        )
        params = doc["parameter_definitions"]
        require(
            all(set(x) == {"trial_id", "config", "objectives", "status"} for x in prefix),
            "Public prefix only",
        )
        folder = root / row["case_id"]
        folder.mkdir()
        task = PaperTask(name, suite="main", seed=seed, journal=folder)
        local = BBOPlaceLocalBridge()
        count = []

        def post(url, payload, timeout, local=local, count=count):
            count.append(1)
            return local.evaluate_payload(payload)

        try:
            task.raw = bbo.create_task(name, seed=seed, max_evaluations=row["total"], post_json=post)
            initial = [x["objectives"]["hpwl"] for x in prefix]
            losses = list(initial)
            opening = dict(
                kind="macro", seed=seed, parameters=params, prefix=prefix, budget=row["budget"], **fields
            )
            with channel(root, key, opening, runtime, cache, program) as (send, receive, log):
                for i in range(row["initial"], row["total"]):
                    request = receive()
                    require(
                        set(request) == {"ask"} and isinstance(request["ask"], dict), "Missing proposal"
                    )
                    candidate = request["ask"]
                    require(set(candidate) == {p["name"] for p in params}, "Missing or extra coordinates")
                    for p in params:
                        v = candidate[p["name"]]
                        require(
                            type(v) in (float, int) and math.isfinite(v) and p["low"] <= v <= p["high"],
                            "Expected a finite value within the declared range",
                        )
                    result = task.evaluate(TrialSuggestion(config=candidate, trial_id=i))
                    losses.append(result.objectives["hpwl"])
                    obs = dict(hpwl=losses[-1], elapsed_seconds=result.elapsed_seconds)
                    send(obs)
                    log.write(encode(dict(config=candidate, **obs)) + b"\n")
        finally:
            task.cleanup()
        require(len(count) == row["budget"] and len(losses) == row["total"], "Wrong evaluation count")
        score, _, _ = score_losses(
            losses,
            initial=row["initial"],
            budget=row["budget"],
            upper_loss=-float(anchor["u"]) if anchor["u"] else None,
            gp_loss=-float(anchor["r"]),
            family="BBOPlace",
        )
        circuits.setdefault(name, {})[seed] = float(score["composite_score"])
        rows.append(
            dict(
                case_id=key,
                part=part,
                calls=len(count),
                initial=len(initial),
                initial_hpwl=min(initial),
                best_hpwl=min(losses),
                anytime=score["anytime_score"],
                final=score["final_score"],
                composite=score["composite_score"],
                trajectory=sha(encode(losses)),
            )
        )
        print("Verified", part, key, flush=True)
    require(
        {x["case_id"] for x in rows} == set(manifest)
        and len(rows) == len(manifest)
        and all(set(values) == {2, 3} for values in circuits.values()),
        "Missing circuit or start",
    )
    aggregate = fmean(fmean(s.values()) for s in circuits.values())
    return rows, dict(circuits=len(circuits), composite=aggregate)


def optimize(cache, program, p, start, limit, root, key):
    from transfer_review.checks.bbob import Capped, LimitReached

    fun = Capped(p, limit)
    points = []
    opening = dict(kind="bbob", start=vector(start, p.dimension), budget=limit, **public_input(p))
    with channel(root, key, opening, "numeric", cache, program) as (send, receive, log):
        while True:
            req = receive()
            if req == {"done": True}:
                break
            require(set(req) == {"ask"}, "Invalid objective call")
            point = vector(req["ask"], p.dimension)
            try:
                y = float(fun(point))
            except LimitReached:
                send({"stop": True})
                break
            obs = dict(y=y, evaluations=fun.calls, final_target_hit=bool(p.final_target_hit))
            send(obs)
            points.append([point, y])
            log.write(encode(dict(x=point, **obs)) + b"\n")
    require(
        0 < fun.calls == p.evaluations == len(points) <= limit
        and bool(p.final_target_hit) == (fun.first_hit is not None),
        "Objective and observer differ",
    )
    return dict(calls=fun.calls, limit=limit, first_hit=fun.first_hit, trajectory=sha(encode(points)))


def coco(cache, part, root, program, state):
    import cocoex
    from protocols.bbob.run import YEAR, INSTANCES, versions, capture_random_state

    manifest = require_phase("bbob", part)
    versions()
    suite = cocoex.Suite("bbob", YEAR, "")
    capture_random_state(state)
    observer = cocoex.Observer("bbob", f"result_folder: {part} algorithm_name: local_submission")
    records = {}
    try:
        for p in suite:
            f, n, i = p.id_triple
            case = f"f{f:02d}/d{n}/i{i}"
            # The source repeater uses the ordinal in this single 15-instance sweep.
            # Consume the same RNG stream in both partitions, never evaluate a skipped task.
            rank = INSTANCES.index(i)
            if case not in manifest:
                p.initial_solution_proposal(rank)
                require(p.evaluations == 0, "Unselected case evaluated")
                continue
            p.observe_with(observer)
            start = p.initial_solution_proposal(rank)
            limit = int(manifest[case]["native_or_project_limit"])
            require(p.evaluations == 0 and limit == 100 * n and rank < 15, "Wrong cap or proposal order")
            stats = optimize(cache, program, p, start, limit, root, case)
            records[f, n, i] = dict(case_id=case, part=part, start=sha(encode(vector(start, n))), **stats)
            if len(records) % 24 == 0:
                print("Verified", part, len(records), flush=True)
    finally:
        suite.free()
        del observer
    require({x["case_id"] for x in records.values()} == set(manifest), "Missing run")
    return records


def evaluate(job, home):
    verify()
    cache = (home / "bench-cache").resolve()
    root = job.destination.resolve()
    start_file = job.starts.resolve() if job.starts else None
    program, record = job.register()
    before = perf_counter()
    os.environ.update(MPLCONFIGDIR=str(cache / "mpl"), XDG_CACHE_HOME=str(cache / "xdg"), MPLBACKEND="Agg")
    with chdir(root):
        meta = {}
        if job.task == "macro":
            cases, score = placement(cache, job.part, root, program, job.runtime)
        else:
            from .bbob_replay import verify_observers
            from protocols.bbob.index_cache import load_catalogs, local_cocopp

            require(digest(start_file) == record["starts"], "Different RNG")
            records = coco(cache, job.part, root, program, start_file)
            cases = list(records.values())
            with local_cocopp(load_catalogs(cache / "bbob-index")) as cp:
                score = verify_observers(cp, records, parts=(job.part,))[job.part]
            meta.update(observer=files_hash(root / "exdata"))
        require(
            digest(program) == record["program"] and read(root / "registered.json") == record,
            "Program changed",
        )
        with (root / "cases.csv").open("x", encoding="utf8", newline="") as stream:
            table = csv.DictWriter(stream, fieldnames=list(cases[0]))
            table.writeheader()
            table.writerows(cases)
        note = dict(
            task=job.task,
            part=job.part,
            registered=digest(root / "registered.json"),
            cases=len(cases),
            calls=sum(x["calls"] for x in cases),
            native=score,
            files={
                name: digest(root / name)
                for name in ("cases.csv", "targets.csv", "rng.json")
                if (root / name).is_file()
            },
            logs={k: files_hash(root / k) for k in ("openings", "steps", "diagnostics")},
            measured_seconds=perf_counter() - before,
            host_only=True,
            model_calls=0,
            test_evaluations=0,
            feedback_dispatched=False,
            **meta,
        )
        publish(note, root / "summary.json")
        if job.part == "dev":
            if job.task == "bbob":
                from .bbob_feedback import audit

                fields = {"curves": audit(cache, root)["native_CDFs"]}
            else:
                fields = {"composite": score["composite"]}
            publish(dict(proposed=True, dispatched=False, content=fields), root / "dev-offer.json")
    return note


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=TASKS)
    p.add_argument("part", choices=PARTS)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--solver", type=Path, required=True, help="A single reviewed Python source file")
    p.add_argument(
        "--runtime", choices=IMAGES, required=True, help="Choose explicitly, see interfaces/*.txt"
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rng", type=Path, help="BBOB recorded NumPy start stream. No implicit seed")
    p.add_argument("--prediction", help="Required for a Dev submission")
    a = p.parse_args()
    spec = Job(
        a.task,
        a.part,
        a.solver.absolute(),
        a.out.absolute(),
        a.runtime,
        a.rng.resolve() if a.rng else None,
        a.prediction,
    )
    print(evaluate(spec, a.home.resolve()))
