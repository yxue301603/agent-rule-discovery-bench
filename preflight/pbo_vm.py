"""Test one-response-per-request IPC between two networkless Linux containers.
No provider access. This procedure only accepts the pinned Fit transport fixture.
"""

from pathlib import Path
from contextlib import contextmanager
from hashlib import sha256
import argparse
import json
import os
import socket
import struct
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

IMAGE = "python:3.11.18-slim-bookworm"
SOCK = "/wire/query.sock"


def serve(i, n, count, synthetic):
    from preflight.pbo_wire import unpack, CODE

    if synthetic:
        objective = sum
    else:
        import ioh
        from importlib.metadata import version

        assert version("ioh") == "0.4.2"
        objective = ioh.get_problem(1, i, n, ioh.ProblemClass.PBO)
    h = sha256()
    ack = sha256()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.bind(SOCK)
        os.chmod(SOCK, 0o666)
        s.listen(1)
        s.settimeout(90)  # Only an offline connectivity diagnostic
        print("waiting", flush=True)
        conn, _ = s.accept()
        with conn, conn.makefile("rb") as reader:
            conn.sendall(struct.pack("!II", n, count))
            for k in range(count):
                q = reader.read((n + 7) // 8)
                if not k:
                    start = perf_counter()
                x = unpack(q, n)
                assert int.from_bytes(q, "big") == k << (-n % 8)
                value = objective(x)
                rep = CODE.pack(value)
                ack.update(rep)
                h.update(q + rep)
                conn.sendall(rep)
            elapsed = perf_counter() - start
            assert reader.read(32) == ack.digest() and not reader.read(1)
    assert synthetic or objective.state.evaluations == count
    print(
        json.dumps(
            dict(
                calls=count,
                trajectory=h.hexdigest(),
                bridge_seconds=elapsed,
                mean_microseconds=elapsed * 1e6 / count,
            )
        ),
        flush=True,
    )


@contextmanager
def communication():
    # A random, anonymous Docker-managed volume. Only the socket is shared.
    name = subprocess.check_output(
        [
            "docker",
            "volume",
            "create",
            "--label",
            "owner=offline-wire-check",
            "--label",
            f"run={uuid4().hex}",
        ],
        text=True,
    ).strip()
    if len(name) != 64 or not all(c in "0123456789abcdef" for c in name):
        raise RuntimeError("Unexpected Docker volume identifier")
    try:
        yield name
    finally:
        subprocess.run(["docker", "volume", "rm", name], check=True, stdout=subprocess.DEVNULL)


def check(cache, ref, synthetic, dimensions=False):
    from transfer_review.checks.common import require, index, digest
    from preflight.pbo_wire import PROBE

    code = Path(__file__).resolve()
    repo = code.parents[1]
    inventory = {r["case_id"]: r for r in index("pbo")}
    initial = json.loads(ref.read_bytes())
    require(initial["probe"] == digest(PROBE), "Previous probe needed")
    cases = initial["runs"]
    keys = {"f01/n16/i1", "f01/n16/i55"}
    if dimensions:
        require(not synthetic, "Use the native evaluator for dimension timings")
        cases = []
        keys = {f"f01/n{n}/i1" for n in (16, 64, 100, 625)}
        for n in (16, 64, 100, 625):
            key = f"f01/n{n}/i1"
            q = int(inventory[key]["native_or_project_limit"])
            # A closed-form checksum for the existing F1/instance 1 wire
            # probe, no access to the internal target and no optimization.
            h = sha256()
            for k in range(q):
                h.update((k << (-n % 8)).to_bytes((n + 7) // 8, "big") + struct.pack("!d", k.bit_count()))
            cases.append(dict(case_id=key, calls=q, trajectory=h.hexdigest(), isolated=False))
    res = []
    for r in cases:
        if r["isolated"] or (synthetic and res):
            continue
        key = r["case_id"]
        i = int(key.split("/i")[-1])
        n = int(key.split("/")[1][1:])
        require(
            key in keys
            and inventory[key]["part"] == "fit"
            and r["calls"] == int(inventory[key]["native_or_project_limit"]),
            "Unreleased Fit case",
        )
        with communication() as name:
            wire = f"{name}:/wire"
            common = [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--platform=linux/arm64",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--tmpfs",
                "/tmp:mode=1777",
            ]
            deps = (
                []
                if synthetic
                else [
                    "-v",
                    str((cache / "pbo-linux/deps").resolve()) + ":/deps:ro",
                    "-e",
                    "PYTHONPATH=/deps",
                ]
            )
            host = (
                common
                + ["-v", wire, "-v", str(repo) + ":/source:ro", "-w", "/source"]
                + deps
                + [
                    IMAGE,
                    "python",
                    "-B",
                    "-u",
                    "-m",
                    "preflight.pbo_vm",
                    "_serve",
                    str(i),
                    str(n),
                    str(r["calls"]),
                    str(int(synthetic)),
                ]
            )
            worker = common + [
                "-v",
                wire + ":ro",
                "--user",
                "65534:65534",
                "-v",
                str(code.with_name("wire_client.py")) + ":/connect.py:ro",
                "-v",
                str(PROBE.resolve()) + ":/probe.py:ro",
                "-w",
                "/tmp",
                IMAGE,
                "python",
                "-I",
                "-B",
                "-u",
                "/connect.py",
            ]
            with subprocess.Popen(host, stdout=subprocess.PIPE, text=True) as proc:
                require(proc.stdout.readline().strip() == "waiting", "Scorer did not start")
                subprocess.run(worker, check=True)
                answer = json.loads(proc.stdout.readline())
                require(proc.wait() == 0 and answer["calls"] == r["calls"], "Host or evaluation count")
            res.append(
                dict(case_id=key, **answer, reference_hash_matches=answer["trajectory"] == r["trajectory"])
            )
            print(key, round(answer["mean_microseconds"], 2), flush=True)
    require(len(res) == (1 if synthetic else len(keys)), "Fit coverage")
    require(all(v["reference_hash_matches"] for v in res), "Wire response checksum differs")
    return dict(
        runs=res,
        synthetic=synthetic,
        model_calls=0,
        fresh_test_calls=0,
        probe=digest(PROBE),
        connector=digest(code.with_name("wire_client.py")),
        reference="F1 original untransformed closed form" if dimensions else "Native macOS IOH",
        scope="Full Fit budgets on selected F1 transport fixtures only. No model timings or new stopping rule.",
    )


def main():
    if sys.argv[1:2] == ["_serve"]:
        return serve(*(int(v) for v in sys.argv[2:]))
    from transfer_review.checks.common import publish

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--ref", type=Path, required=True)
    p.add_argument("--out", type=Path)
    p.add_argument("--synthetic", action="store_true")
    p.add_argument("--dimensions", action="store_true")
    a = p.parse_args()
    publish(check(a.cache, a.ref, a.synthetic, a.dimensions), a.out)


if __name__ == "__main__":
    main()
