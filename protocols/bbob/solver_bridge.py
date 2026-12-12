"""Isolate the public optimization callback from COCO's bookkeeping objects.

This adapter is for reviewed, trusted local Python solvers only. Its job is
to keep problem identities and cross-trial state out of the solver API. It
does not sandbox programs that read the file system or use external services.
"""
from __future__ import annotations

import json
import math
from numbers import Real
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def send(stream, obj):
    stream.write(json.dumps(obj, allow_nan=False) + "\n")
    stream.flush()


def receive(stream):
    line = stream.readline()
    if not line:
        raise RuntimeError("solver or evaluator closed without finishing")
    return json.loads(line)


def vector(x, dimension):
    values = list(x)
    if len(values) != dimension or any(isinstance(v, bool) or not isinstance(v, Real) for v in values):
        raise ValueError("expected a real vector of the problem dimension")
    values = list(map(float, values))
    if not all(map(math.isfinite, values)):
        raise ValueError("nonfinite point")
    return values


class Objective:
    """Only public data listed in COCO's experimental setup."""

    def __init__(self, public):
        self.dimension = public["dimension"]
        self.number_of_objectives = public["number_of_objectives"]
        self.number_of_constraints = public["number_of_constraints"]
        self.initial_solution = public["initial_solution"]
        self.lower_bounds = public["lower_bounds"]
        self.upper_bounds = public["upper_bounds"]
        self.final_target_hit = False
        self.evaluations = 0

    def __call__(self, x):
        send(sys.__stdout__, ["evaluate", vector(x, self.dimension)])
        y, self.evaluations, self.final_target_hit = receive(sys.stdin)
        return y


def worker():
    sys.stdout = sys.stderr  # ordinary solver prints must not enter the protocol
    public, x0 = receive(sys.stdin)
    fun = Objective(public)
    solve = runpy.run_path("solver.py")["fmin"]
    send(sys.__stdout__, ["return", vector(solve(fun, x0), fun.dimension)])


def public_input(problem):
    dim = problem.dimension
    return dict(dimension=dim,
                number_of_objectives=problem.number_of_objectives,
                number_of_constraints=problem.number_of_constraints,
                initial_solution=vector(problem.initial_solution, dim),
                lower_bounds=vector(problem.lower_bounds, dim),
                upper_bounds=vector(problem.upper_bounds, dim))


def external_fmin(problem, x0, source: bytes):
    """One fresh interpreter per trial. No case names, prior cases or keys."""
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "LANG", "LC_ALL") if k in os.environ}
    env.update(OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    with tempfile.TemporaryDirectory() as temp:
        (Path(temp) / "solver.py").write_bytes(source)
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
            cwd=temp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            encoding="utf-8",
        ) as proc:
            try:
                send(proc.stdin, [public_input(problem), vector(x0, problem.dimension)])
                while True:
                    op, raw = receive(proc.stdout)
                    x = vector(raw, problem.dimension)
                    if op == "return":
                        proc.stdin.close()
                        if proc.wait():
                            raise RuntimeError("solver exited unsuccessfully")
                        return x
                    if op != "evaluate":
                        raise ValueError(f"unexpected solver message {op!r}")
                    y = problem(x)
                    send(proc.stdin, [float(y), problem.evaluations, bool(problem.final_target_hit)])
            finally:
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    worker()
