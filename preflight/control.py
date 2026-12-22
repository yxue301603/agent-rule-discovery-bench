"""Two-container check of a native BOPTEST controller and Alchemy timestep transport."""

import argparse
from contextlib import redirect_stdout
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from transfer_review.checks.common import REPO, require, index, publish, digest
from transfer_review.review import encode
from transfer_review.plan import read
from .pbo_vm import IMAGE, communication

PROBE = Path(__file__).with_name("control_probe.py")
SOCK = "/wire/control.sock"


def alchemy(send, part):
    from protocols.alchemy import assets

    assets.check_dependencies()
    assets.activate(Path("/native/cache"))
    from protocols.alchemy import native

    require(part in ("fit", "dev"), "Only staged unscored smoke tests")
    item = next(r for r in index("alchemy") if r["part"] == part)
    episode = int(item["case_id"].split("-")[-1])
    env = native.environment(native.fixed_episodes()[episode])

    def choose(ts):
        value = send(native.encode_timestep(ts))
        require(value == 0, "Unexpected action")
        return value

    def finish(ts):
        require(send(native.encode_timestep(ts)) is None, "Terminal action")

    scores, actions = native.interact(env, choose, finish)
    require(len(actions) == 200 and len(scores) == 10 and set(actions) == {0}, "Different native schedule")
    return dict(
        part=part,
        case=item["case_id"],
        steps=len(actions),
        trials=len(scores),
        public_dimensions=39,
        mode="Native action zero for timing/shape only, no reference ranking",
    )


def native_record(value):
    # The published runner validates after a row.json round-trip. This also
    # makes NumPy float64 a JSON number without relaxing finite-value checks.
    return json.loads(json.dumps(value, allow_nan=False))


def building(send, part):
    from protocols.boptest import run

    root = Path("/native")
    case = next(c for c in run.schedule(root) if c[0] == "bestest_hydronic")
    key = f"{case[0]}/{case[2]}/{case[3]}/{case[1]}"
    require(
        next(r["part"] for r in index("boptest") if r["case_id"] == key) == part == "fit",
        "Only original Fit",
    )
    sys.path.insert(0, str(root))
    from examples.python.controllers import baseline

    initialize = baseline.initialize
    step = baseline.compute_control

    def start():
        control = send(b"null\n")
        require(control == initialize(), "Different initial action")
        return control

    def compute(y):
        answer = send(encode(y) + b"\n")
        require(answer == step(y), "Different control")
        return answer

    with TemporaryDirectory() as temp:
        old = os.getcwd()
        os.chdir(temp)
        try:
            Path("version.txt").write_bytes((root / "version.txt").read_bytes())
            with (
                patch.object(baseline, "initialize", start),
                patch.object(baseline, "compute_control", compute),
            ):
                rec = native_record(run.run_case(root, case))
            run.validate(rec, case)
        finally:
            os.chdir(old)
    return dict(part=part, case=key, record=rec)


def serve(task, part):
    h = sha256()
    messages = 0
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.bind(SOCK)
        os.chmod(SOCK, 0o666)
        sock.listen(1)
        sock.settimeout(90)
        print("listening", flush=True)
        conn, _ = sock.accept()
        with conn, conn.makefile("rb") as rx:

            def send(payload):
                nonlocal messages
                conn.sendall(payload)
                answer = rx.readline()
                require(answer, "Missing response")
                h.update(payload + answer)
                messages += 1
                return json.loads(answer)

            with redirect_stdout(sys.stderr):
                rec = {"alchemy": alchemy, "boptest": building}[task](send, part)
            conn.shutdown(socket.SHUT_WR)
            require(not rx.read(1), "Extra action")
    print(json.dumps(dict(**rec, frames=messages, transcript=h.hexdigest()), allow_nan=False), flush=True)


def check(home, task):
    cache = home / "bench-cache"
    items = []
    for part in ("fit", "dev") if task == "alchemy" else ("fit",):
        with communication() as name:
            common = [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--read-only",
                "--network",
                "none",
                "--cap-drop",
                "ALL",
                "--tmpfs",
                "/tmp:mode=1777",
            ]
            wire = f"{name}:/wire"
            host = common + [
                "-v",
                wire,
                "-v",
                str(REPO) + ":/source:ro",
                "-w",
                "/source",
                "-v",
                str(cache / task) + ":/native:ro",
            ]
            worker = common + [
                "--platform=linux/arm64",
                "--user",
                "65534:65534",
                "-v",
                wire + ":ro",
                "-w",
                "/tmp",
                "-v",
                str(PROBE.resolve()) + ":/probe.py:ro",
            ]
            if task == "alchemy":
                host += [
                    "--platform=linux/arm64",
                    "-v",
                    str(cache / "alchemy-linux/deps") + ":/deps:ro",
                    "-e",
                    "PYTHONPATH=/deps",
                    IMAGE,
                    "python",
                ]
            else:
                host += ["--platform=linux/amd64", "--entrypoint", "python", "rule-bop:0.9.0"]
                worker += [
                    "-v",
                    str(cache / "boptest/examples/python/controllers/baseline.py") + ":/baseline.py:ro",
                ]
            host += ["-u", "-B", "-m", "preflight.control", "_host", task, part]
            worker += [IMAGE, "python", "-I", "-B", "-u", "/probe.py", task]
            with subprocess.Popen(host, stdout=subprocess.PIPE, text=True) as proc:
                require(proc.stdout.readline().strip() == "listening", "Scorer failed to start")
                subprocess.run(worker, check=True)
                line = proc.stdout.readline()
                require(proc.wait() == 0 and line, "Missing host report")
                result = json.loads(line)
            require(
                result["part"] == part and result["frames"] == (201 if task == "alchemy" else 15),
                "Native response count",
            )
            if task == "boptest":
                from protocols.boptest import run

                rec = result["record"]
                case = tuple(rec["case"])
                run.validate(rec, case)
                old = read(run.case_file(home / "bench-results/bop/bestest_hydronic", case))
                result["non_time_matches"] = all(
                    old["kpis"][k] == rec["kpis"][k] for k in run.KPI if k != "time_rat"
                )
                result["time_rat_direct"] = old["kpis"]["time_rat"]
            print(task, part, result["frames"], flush=True)
            items.append(result)
    return dict(
        task=task,
        worker=digest(PROBE),
        examples=items,
        model_calls=0,
        new_test_actions=0,
        scope="Signal and reset tests only, not a score for any agent.",
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["_host"]:
        serve(*sys.argv[2:])
    else:
        p = argparse.ArgumentParser(description=__doc__)
        p.add_argument("task", choices=("alchemy", "boptest"))
        p.add_argument("--home", type=Path, default=REPO.parent)
        p.add_argument("--out", type=Path, required=True)
        args = p.parse_args()
        publish(check(args.home.resolve(), args.task), args.out)
