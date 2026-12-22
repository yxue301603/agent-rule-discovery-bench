"""Offline Fit/Dev process tests. Only pinned reference probes, never a live CLI."""

from dataclasses import replace
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import subprocess
from contextlib import contextmanager
from transfer_review.checks.common import BASE, require, publish, index, digest
from transfer_review.review import encode
from protocols.agentic_bbo.run import family_contract
from protocols.bbob.solver_bridge import vector, public_input

PROBE = Path(__file__).with_name("probe_policy.py")
CONTRACTS = Path(__file__).with_name("interfaces")


def reviewed_program(task, received):
    """Integration mode accepts only the byte-identical local example."""
    require(task in ("macro", "bbob"), "No selected reference")
    path = CONTRACTS / f"example_{task}.py"
    require(
        received.is_file() and not received.is_symlink() and received.read_bytes() == path.read_bytes(),
        "Expected an exact reference implementation",
    )
    return path


def isolated(image, *, deps=None, reference=None):
    program = reviewed_program(*reference) if reference is not None else None
    return program_io(image, deps=deps, program=program)


@contextmanager
def program_io(image, *, deps=None, program=None, errors=None):
    """One fresh process per case. Mount a single reviewed Python file, never a workspace."""
    adapter = PROBE if program is None else CONTRACTS / "worker.py"
    cmd = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--platform=linux/arm64",
        "-i",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--user",
        "65534:65534",
        "--tmpfs",
        "/tmp:mode=1777",
        "-v",
        str(adapter.resolve()) + ":/policy.py:ro",
        "-w",
        "/tmp",
    ]
    if program is not None:
        require(program.is_file() and not program.is_symlink(), "Expected one regular submission file")
        cmd += ["-v", str(program.resolve()) + ":/submission.py:ro"]
    if deps:
        cmd += ["-v", str(deps.resolve()) + ":/deps:ro"]
    cmd += [image, "python", "-I", "-B", "-u", "/policy.py"]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=errors,
        env={**os.environ, "PREPARE_HOST_CANARY": "host-only"},
    ) as proc:
        completed = False

        def recv():
            nonlocal completed
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Isolated reference exited without a result")
            msg = json.loads(line)
            completed = msg == {"done": True}
            return msg

        def send(item):
            proc.stdin.write(encode(item) + b"\n")
            proc.stdin.flush()

        try:
            require(recv() == {"clean": True}, "Isolation probe failed")
            yield send, recv
            require(completed or recv() == {"done": True}, "Unexpected additional requests")
            require(proc.stdout.read() == b"", "Unexpected output after completion")
        finally:
            proc.stdin.close()
        require(proc.wait() == 0, "Container exit")


def macro(cache, out, *, received=None):
    from transfer_review.checks.macro import backend

    # The original loader compares absolute source paths, including when the
    # machine reuses an already verified cache through a directory link.
    root = (cache / "macro/upstream").resolve()
    cases = family_contract(root, "BBOPlace")
    bbo, Algorithm = backend(root)
    from bbo.core import TrialObservation
    from bbo.experiments.tasks import PaperTask
    from bbo.experiments.scoring import score_losses
    from bbo.tasks.bboplace.local_service import BBOPlaceLocalBridge

    parts = {r["case_id"]: r["part"] for r in index("macro")}
    old = {r["case_id"]: r for r in json.loads((BASE / "evidence/macro.json").read_bytes())["runs"]}
    records = []
    for row, ref, prefix in cases:
        name, seed = row["task"], row["seed"]
        key = f"{name}/{seed}"
        part = parts[key]
        if part == "test":
            continue
        area = out / row["case_id"]
        area.mkdir()
        task = PaperTask(name, suite="main", seed=seed, journal=area)
        live = BBOPlaceLocalBridge()
        calls = []

        def post(url, payload, timeout, calls=calls, live=live):
            calls.append(1)
            return live.evaluate_payload(payload)

        task.raw = bbo.create_task(name, seed=seed, max_evaluations=row["total"], post_json=post)
        init = dict(
            strategy="fixed_configurations",
            seed=seed,
            count=len(prefix),
            configurations=[t.suggestion.config for t in task.prefix],
            source="verified_shared_prefix",
        )
        spec = replace(
            task.spec,
            metadata={"benchmark_protocol": dict(name="wf130_shared_prefix", initialization=init)},
        )
        algo = Algorithm()
        algo.setup(spec, seed=seed)
        algo.replay(task.prefix)
        losses = [t.objectives["hpwl"] for t in task.prefix]
        published = json.loads(
            (root / "bbo/experiments/assets/main" / (row["case_id"] + ".json")).read_bytes()
        )
        params = published["parameter_definitions"]
        facts = {k: published[k] for k in ("visible_task_id", "short_task", "task_facts", "objective")}
        require(
            facts["visible_task_id"] == name
            and set(facts["task_facts"]) == {"overview", "scoring", "domain_knowledge", "submission"},
            "Unexpected public description",
        )
        require(all(p["type"] == "float" and not p["log"] for p in params), "Different search space")
        require(
            all(
                set(r) == {"trial_id", "config", "objectives", "status"}
                and set(r["objectives"]) == {"hpwl"}
                for r in prefix
            ),
            "Unexpected baseline metadata",
        )
        try:
            ref_program = ("macro", received) if received is not None else None
            with isolated("python:3.11.18-slim-bookworm", reference=ref_program) as (send, recv):
                send(
                    dict(
                        kind="macro",
                        seed=seed,
                        parameters=params,
                        prefix=prefix,
                        budget=row["budget"],
                        **facts,
                    )
                )
                for i in range(row["initial"], row["total"]):
                    msg = recv()
                    proposal = replace(algo.ask(), trial_id=i)
                    require(msg == {"ask": proposal.config}, "Different Random Search action")
                    answer = task.evaluate(proposal)
                    require(set(answer.objectives) == {"hpwl"}, "Unexpected public result")
                    algo.tell(TrialObservation.from_evaluation(proposal, answer))
                    losses.append(answer.objectives["hpwl"])
                    send(dict(hpwl=losses[-1], elapsed_seconds=answer.elapsed_seconds))
        finally:
            task.cleanup()
        require(len(calls) == row["budget"] == 200, "Physical query count")
        score, _, _ = score_losses(
            losses,
            initial=row["initial"],
            budget=row["budget"],
            upper_loss=-float(ref["u"]) if ref["u"] else None,
            gp_loss=-float(ref["r"]),
            family="BBOPlace",
        )
        for field in ("initial_loss", "final_loss", "composite_score"):
            require(score[field] == old[key][field], f"Score changed for {key} {field}")
        records.append(
            dict(
                case_id=key,
                part=part,
                calls=len(calls),
                initial=len(prefix),
                composite=score["composite_score"],
                trajectory=sha256(encode(losses)).hexdigest(),
            )
        )
        print(key, len(calls), flush=True)
    require(len(records) == len(old) == 16, "Missing non-Test case")
    return records


def bbob(cache, out, *, entire=False, direct=False, progress=None, received=None):
    require(not (direct and received is not None), "Reference code runs only in the offline worker")
    import cocoex
    from protocols.bbob.run import capture_random_state, YEAR, INSTANCES, versions
    from transfer_review.checks.bbob import Capped, LimitReached
    from contextlib import chdir

    versions()
    manifest = {r["case_id"]: r for r in index("bbob")}
    suite = cocoex.Suite("bbob", YEAR, "")
    with chdir(out):
        capture_random_state(BASE / "reference/nelder_mead_rng.json")
    repeater = cocoex.ExperimentRepeater(1)
    records = []
    try:
        for problem in suite:
            f, n, i = problem.id_triple
            # First contiguous native blocks including early convergence,
            # cap with no hit and a cap after first hit. No solver on Test.
            if not entire and (n != 2 or f > 8):
                break
            key = f"f{f:02d}/d{n}/i{i}"
            rec = manifest[key]
            if rec["part"] == "test":
                problem.initial_solution_proposal(INSTANCES.index(i))
                require(problem.evaluations == 0, "Held-out call")
                continue
            require(sum(repeater.trials(problem)) == INSTANCES.index(i), "RNG order")
            fun = Capped(problem, 100 * n)
            require(fun.limit == int(rec["native_or_project_limit"]), "Cap changed")
            start = repeater.initial_solution_proposal(problem)
            points = []
            if direct:
                from scipy.optimize import fmin

                def objective(x, fun=fun, points=points):
                    value = fun(x)
                    points.append([x.tolist(), float(value)])
                    return value

                try:
                    terminal = fmin(objective, start, disp=False)
                    objective(terminal)
                except LimitReached:
                    pass
            else:
                ref_program = ("bbob", received) if received is not None else None
                with isolated(
                    "python:3.13.7-slim-bookworm", deps=cache / "policy-linux/deps", reference=ref_program
                ) as (send, recv):
                    send(
                        dict(
                            kind="bbob",
                            start=list(map(float, start)),
                            budget=fun.limit,
                            **public_input(problem),
                        )
                    )
                    while True:
                        req = recv()
                        if req == {"done": True}:
                            # worker already returned. The transport expects a single completion.
                            break
                        require(set(req) == {"ask"}, "Not a native query")
                        point = vector(req["ask"], n)
                        try:
                            value = float(fun(point))
                        except LimitReached:
                            send({"stop": True})
                            break
                        points.append([point, value])
                        send(
                            dict(
                                y=value,
                                evaluations=fun.calls,
                                final_target_hit=bool(problem.final_target_hit),
                            )
                        )
            require(fun.calls == problem.evaluations == len(points) <= 100 * n, "Counter mismatch")
            repeater.track(problem)
            records.append(
                dict(
                    case_id=key,
                    part=rec["part"],
                    calls=fun.calls,
                    first_hit=fun.first_hit,
                    trajectory=sha256(encode(points)).hexdigest(),
                )
            )
            if progress is not None:
                progress(records[-1])
        require(len(records) == (1440 if entire else 80), "Non-Test coverage")
    finally:
        suite.free()
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("macro", "bbob"))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--received-probe", type=Path, help="Only the byte-identical reference fixture")
    opts = parser.parse_args()
    if opts.received_probe:
        require(
            opts.received_probe.is_file()
            and not opts.received_probe.is_symlink()
            and opts.received_probe.read_bytes() == PROBE.read_bytes(),
            "Not the public reference fixture",
        )
        PROBE = opts.received_probe.resolve()
    out = opts.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    records = globals()[opts.task](opts.cache.resolve(), out)
    publish(
        dict(
            task=opts.task,
            scope="Reference transport only",
            records=records,
            fresh_test_calls=0,
            model_calls=0,
            probe=digest(PROBE),
        ),
        out / "summary.json",
    )
