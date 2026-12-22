"""Lossless, synchronous PBO check entirely inside the local Linux VM.

Uses the existing compiler image and an ephemeral Docker volume. Each actor
receives a fresh socket and a single submission, never the scorer or targets.
"""

import argparse
import json
import struct
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from preflight.ioh_xdr import TARGETS
from preflight.pbo_vm import IMAGE, communication
from transfer_review.checks.common import publish, require

from .pbo_source import RELEASE, REV, check_existing
from .pbo_worker import DUPLICATES
from .plan import limits

BUILDER = "r-base:4.4.3"
BASE = [
    "docker",
    "run",
    "--rm",
    "--pull=never",
    "--network=none",
    "--platform=linux/arm64",
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--tmpfs",
    "/tmp:mode=1777,exec",
    "-w",
    "/tmp",
]
PROBE = b"""n=0
k=0
def respond(message):
    global n,k
    if k==0:
        n=message['length']
    result=format(k,f'0{n}b')
    k+=1
    return result
"""


def build(refs, tmp):
    check_existing(refs)
    src = refs / RELEASE / "src"
    kernel = Path(__file__).with_name("pbo_socket.cpp").resolve()
    inc = (
        "Template",
        "Problems",
        "Suites",
        "Problems/common_used_functions",
        "Problems/BBOB/bbob_common_used_functions",
    )
    cmd = BASE + [
        "-v",
        f"{tmp}:/build",
        "-v",
        f"{src}:/native:ro",
        "-v",
        f"{kernel}:/socket.cpp:ro",
        BUILDER,
        "g++",
        "-std=c++11",
        "-O2",
        *["-I/native/" + p for p in inc],
        "/socket.cpp",
        "/native/Template/IOHprofiler_common.cpp",
        "/native/Problems/BBOB/bbob_common_used_functions/coco_transformation.cpp",
        "-o",
        "/build/kernel",
    ]
    run = subprocess.run(cmd, capture_output=True, check=False)
    if run.returncode:
        raise RuntimeError(run.stderr.decode(errors="replace")[-2300:])
    return tmp / "kernel"


def evaluate(kernel, key, part, source):
    cap = limits("pbo", part)[key]
    f, n, i = (int(x[1:]) for x in key.split("/"))
    target = TARGETS[n][f - 1] if n in TARGETS else None
    with TemporaryDirectory() as tmp, communication() as volume:
        solver = Path(tmp) / "submission.py"
        solver.write_bytes(source)
        solver.chmod(0o444)
        wire = f"{volume}:/wire"
        host = BASE + [
            "-v",
            wire,
            "-v",
            f"{kernel}:/kernel:ro",
            BUILDER,
            "/kernel",
            str(f),
            str(n),
            str(i),
            str(cap),
            str(target) if target is not None else "inf",
        ]
        actor = Path(__file__).with_name("pbo_actor.py").resolve()
        commands = BASE + [
            "--user",
            "65534:65534",
            "-v",
            wire + ":ro",
            "-v",
            f"{solver}:/submission.py:ro",
            "-v",
            f"{actor}:/actor.py:ro",
            IMAGE,
            "python",
            "-I",
            "-B",
            "/actor.py",
        ]
        with subprocess.Popen(host, stdout=subprocess.PIPE, text=True) as proc:
            require(proc.stdout.readline().strip() == "ready", "Linux kernel did not start")
            sent = json.loads(subprocess.check_output(commands))
            record = json.loads(proc.stdout.readline())
            require(proc.wait() == 0 and sent["calls"] == record["calls"] <= cap, "Native call count")
        record["trajectory"] = sent["trajectory"]
        record["target"] = target
        record["first_hit"] = record["first_hit"] or None
        return record


def verify_identity(row):
    """Generate the expected packed F1, instance 1 transcript independently."""
    n = row["length"]
    require(n in (16, 64, 100, 625), "Wrong length")
    total = limits("pbo", "fit")[f"f01/n{n}/i1"]
    target = TARGETS[n][0] if n in TARGETS else None
    require(row["calls"] == total and row["target"] == target, "Fit cap or target")
    ref = sha256()
    best = 0
    first = None
    for k in range(total):
        value = k.bit_count()
        ref.update((k << (-n % 8)).to_bytes((n + 7) // 8, "big") + struct.pack("!d", value))
        best = max(best, value)
        if first is None and target is not None and value >= target:
            first = k + 1
    require(
        row["trajectory"] == ref.hexdigest()
        and row["best_internal"] == row["best_external"] == best
        and row["first_hit"] == first,
        "F1 trace, best value or first hit differs",
    )
    return total


def verify_duplicate(row):
    # Crosschecked on the dated fixed F1, n=16, i=2, all-zero probe in preflight.legacy.
    external = -296.97212281961561
    count = limits("pbo", "fit")["f01/n16/i2"]
    expected = sha256((b"\x00\x00" + struct.pack("!d", external)) * count).hexdigest()
    require(
        row["calls"] == count
        and row["trajectory"] == expected
        and row["first_hit"] is None
        and row["target"] is None
        and row["best_external"] == external
        and row["best_internal"] == 10,
        "Transformed zero-string replay differs",
    )


def check(refs):
    probes = []
    with TemporaryDirectory() as tmp:
        kernel = build(refs, Path(tmp))
        for n in (16, 64, 100, 625):
            key = f"f01/n{n}/i1"
            total = limits("pbo", "fit")[key]
            row = evaluate(kernel, key, "fit", PROBE)
            verify_identity({"length": n, **row})
            probes.append({"length": n, **row})
            print(n, total, round(row["seconds"], 3), flush=True)
        same = evaluate(kernel, "f01/n16/i2", "fit", DUPLICATES)
        verify_duplicate(same)
    return {
        "task": "pbo",
        "revision": REV,
        "fit_length_probe": probes,
        "duplicate_probe": same,
        "test_evaluations": 0,
        "model_calls": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(check(args.refs.resolve()), args.out)
