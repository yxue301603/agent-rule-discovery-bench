"""Two-container control adapter using the unmodified TestCase.run_case path.

The control program receives names and units before initialize(), then current
measurements only. Forecasts, scenario identity and simulator files stay out.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from protocols.boptest import run
from transfer_review.checks.common import REPO, publish, require
from transfer_review.review import encode, sha

from .plan import limits
from .worker_io import worker

ADAPTER = b"""
def respond(message):
    global inputs, measurements
    if "inputs" in message:
        inputs = message["inputs"]
        measurements = message["measurements"]
        return initialize()
    return compute_control(message["observed"])
"""


def key_of(case):
    name, tariff, period, day = case
    return f"{name}/{period}/{day}/{tariff}"


def case_for(root, key, part):
    require(key in limits("boptest", part), "Unregistered training scenario")
    return next(case for case in run.schedule(root) if key_of(case) == key)


def compute(key, part):
    root = Path("/native")
    case = case_for(root, key, part)
    sys.path.insert(0, str(root))
    from examples.python.controllers import baseline
    from testcase import TestCase

    fields = {}
    active = None
    original = TestCase.set_step

    def capture(tc, step):
        nonlocal active
        active = tc
        return original(tc, step)

    def describe(tc):
        for name, meta in (("inputs", tc.get_inputs()), ("measurements", tc.get_measurements())):
            fields[name] = {k: v["Unit"] for k, v in run.call(meta).items()}

    def emit(data):
        sys.stdout.buffer.write(b"LOCAL_FRAME " + encode(data) + b"\n")
        sys.stdout.buffer.flush()

    def request(data):
        emit(data)
        control = json.loads(sys.stdin.buffer.readline())
        require(
            type(control) is dict and control.keys() <= fields["inputs"].keys(), "Unexpected control"
        )
        return control

    def start():
        # set_step is also called inside TestCase.__init__, before metadata
        # exists. Query only when the reference actually hands off control.
        require(active is not None, "TestCase unavailable")
        describe(active)
        return request(fields)

    def follow(y):
        return request({"observed": y})

    with TemporaryDirectory() as tmp:
        previous = Path.cwd()
        try:
            os.chdir(tmp)
            Path("version.txt").write_bytes((root / "version.txt").read_bytes())
            with (
                patch.object(TestCase, "set_step", capture),
                patch.object(baseline, "initialize", start),
                patch.object(baseline, "compute_control", follow),
            ):
                result = run.run_case(root, case)
            emit({"result": result})
        finally:
            os.chdir(previous)


def evaluate(cache, key, part, source):
    root = cache / "boptest"
    case = case_for(root, key, part)
    cmd = [
        "docker",
        "run",
        "--platform=linux/amd64",
        "--pull=never",
        "--network=none",
        "--rm",
        "-i",
        "--read-only",
        "--cap-drop=ALL",
        "--tmpfs",
        "/tmp:mode=1777,exec",
        "-v",
        f"{REPO}:/source:ro",
        "-w",
        "/source",
        "-v",
        f"{root}:/native:ro",
        "--entrypoint",
        "python",
        "rule-bop:0.9.0",
        "-B",
        "-m",
        "transfer_v2.bop_control",
        "--native",
        key,
        part,
    ]
    with (
        worker(source + b"\n" + ADAPTER) as send,
        subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc,
    ):

        def receive():
            for line in proc.stdout:
                if line.startswith(b"LOCAL_FRAME "):
                    return json.loads(line[len(b"LOCAL_FRAME ") :])
            raise RuntimeError("Missing simulator message")

        try:
            for i in range(15):
                frame = receive()
                require(
                    set(frame) == ({"inputs", "measurements"} if i == 0 else {"observed"}),
                    "Control timing or field mismatch",
                )
                answer = send(frame)
                proc.stdin.write(encode(answer) + b"\n")
                proc.stdin.flush()
            result = receive()["result"]
        finally:
            proc.stdin.close()
        require(proc.wait() == 0, "Simulator failure")
    run.validate(result, case)
    return result


def check(cache):
    # One original Fit scenario to check real control, not another Dev request.
    key = "bestest_hydronic/peak_heat_day/318/constant"
    root = cache / "boptest"
    case_for(root, key, "fit")
    source = (root / "examples/python/controllers/baseline.py").read_bytes()
    result = evaluate(cache, key, "fit", source)
    return {
        "task": "boptest",
        "part": "fit",
        "raw_host_only": result,
        "program": sha(source),
        "model_calls": 0,
        "test_evaluations": 0,
    }


if __name__ == "__main__":
    if sys.argv[1:2] == ["--native"]:
        compute(*sys.argv[2:])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--cache", type=Path, required=True)
        parser.add_argument("--out", type=Path)
        args = parser.parse_args()
        publish(check(args.cache.resolve()), args.out)
