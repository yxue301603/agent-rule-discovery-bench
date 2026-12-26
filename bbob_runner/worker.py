"""Untrusted side of the NDJSON protocol. No access to COCO, identities or credentials."""

import base64
import io
import json
import math
import os
import random
import runpy
import sys
from numbers import Real
from pathlib import Path


def emit(**item):
    sys.__stdout__.write(json.dumps(item, allow_nan=False, ensure_ascii=True) + "\n")
    sys.__stdout__.flush()


class Notes(io.TextIOBase):
    def write(self, data):
        if data and data != "\n":
            emit(note=data)
        return len(data)


class Exhausted(BaseException):
    pass


def vector(x, d):
    vals = list(x)
    if len(vals) != d or any(not isinstance(v, Real) or isinstance(v, bool) for v in vals):
        raise ValueError("Expected a real vector of length D")
    result = list(map(float, vals))
    if not all(map(math.isfinite, result)):
        raise ValueError("Expected finite coordinates")
    return result


class Objective:
    def __init__(self, opening):
        for k in (
            "dimension",
            "number_of_objectives",
            "number_of_constraints",
            "initial_solution",
            "lower_bounds",
            "upper_bounds",
        ):
            setattr(self, k, opening["public"][k])
        self.evaluations = opening.get("used", 0)
        self.final_target_hit = opening.get("hit", False)

    def __call__(self, x):
        emit(ask=vector(x, self.dimension))
        msg = json.loads(sys.stdin.readline())
        if msg.get("stop"):
            raise Exhausted()
        self.evaluations = msg["evaluations"]
        self.final_target_hit = msg["final_target_hit"]
        return msg["y"]


def export_file(path, data):
    if isinstance(data, str):
        data = data.encode()
    emit(exports={path: {"base64": base64.b64encode(data).decode("ascii")}})


def track_materials(event, args):
    """Record attempts to open inherited files. An open is not proof that the contents mattered."""
    if event != "open" or not args or not isinstance(args[0], (str, bytes)):
        return
    try:
        path = Path(os.fsdecode(args[0])).resolve()
        if path.is_relative_to("/input/materials") and path.is_file():
            emit(material=path.relative_to("/input/materials").as_posix())
    except (OSError, RuntimeError, ValueError):
        return


def main():
    up = {
        p.parent.name for p in Path("/sys/class/net").glob("*/flags") if int(p.read_text(), 16) & 1
    }
    if up != {"lo"} or os.getuid() == 0 or Path("/var/run/docker.sock").exists():
        raise RuntimeError("Invalid worker isolation")
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    sys.path.insert(0, "/deps")
    import numpy as np

    Path("materials").symlink_to("/input/materials", target_is_directory=True)
    sys.path.append("/input/materials")
    sys.stdout = Notes()
    emit(clean=True)
    conf = json.loads(sys.stdin.readline())
    random.seed(conf["seed"])
    np.random.seed(conf["seed"])
    sys.addaudithook(track_materials)
    program = "/input/submission.py"
    try:
        if conf["analysis"]:
            runpy.run_path(program, run_name="__main__", init_globals={"export_file": export_file})
        else:
            start = conf["opening"]
            fun = Objective(start)
            limit = start.get("stop_at", start["budget"])
            solve = runpy.run_path(program)["fmin"]
            result = solve(fun, list(start["x0"]))
            # The host, not a mutable Objective attribute, decides whether to charge another FE.
            emit(returned=vector(result, fun.dimension) if fun.evaluations < limit else None)
    except Exhausted:
        pass
    except BaseException as exc:  # noqa: BLE001 - handle sys.exit from participant code too
        emit(failure=f"{type(exc).__name__}: {exc}")
        return
    emit(done=True)


if __name__ == "__main__":
    main()
