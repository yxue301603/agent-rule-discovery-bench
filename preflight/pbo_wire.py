"""Lossless transport of one bitstring per query. Host sees all native state.
Use only for local reference checks. No chosen target or assumed early stopping.
"""

import argparse
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import struct
import subprocess
import sys
from time import perf_counter
from transfer_review.checks.common import require, index, publish, digest

PROBE = Path(__file__).with_name("pbo_probe.py")
CODE = struct.Struct("!d")
BITS = tuple(tuple((b >> j) & 1 for j in range(7, -1, -1)) for b in range(256))


def unpack(query, n):
    if len(query) != (n + 7) // 8 or query[-1] & ((1 << (-n % 8)) - 1):
        raise ValueError("Byte count or padding mismatch")
    return [bit for b in query for bit in BITS[b]][:n]


def bytes_needed():
    counts = {"queries": 0, "packed": 0, "json_point_and_newline": 0, "returned_binary64": 0}
    for r in index("pbo"):
        if r["part"] != "test":
            continue
        n = int(r["case_id"].split("/")[1][1:])
        q = int(r["native_or_project_limit"])
        counts["queries"] += q
        counts["packed"] += q * ((n + 7) // 8)
        counts["json_point_and_newline"] += q * (2 * n + 2)
        counts["returned_binary64"] += q * CODE.size
    return counts


def probe(i, isolated):
    import ioh

    require(version("ioh") == "0.4.2", "Use pinned host")
    key = f"f01/n16/i{i}"
    row = next(r for r in index("pbo") if r["case_id"] == key)
    require(row["part"] == "fit", "Only an existing Fit instance")
    n = 16
    limit = int(row["native_or_project_limit"])
    obj = ioh.get_problem(1, i, n, ioh.ProblemClass.PBO)
    cmd = (
        [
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
            str(PROBE.resolve()) + ":/probe.py:ro",
            "-w",
            "/tmp",
            "python:3.11.18-slim-bookworm",
            "python",
            "-I",
            "-B",
            "-u",
            "/probe.py",
        ]
        if isolated
        else [sys.executable, "-I", "-B", "-u", str(PROBE)]
    )
    h = sha256()
    audit = sha256()
    start = perf_counter()
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        try:
            worker.stdin.write(struct.pack("!II", n, limit))
            worker.stdin.flush()
            for k in range(limit):
                q = worker.stdout.read((n + 7) // 8)
                if k == 0:
                    first = perf_counter()
                bits = unpack(q, n)
                require(int.from_bytes(q, "big") == k, "Probe changed")
                y = obj(bits)
                if i == 1:
                    require(y == sum(bits), "Incorrect native observation")
                reply = CODE.pack(y)
                h.update(q + reply)
                audit.update(reply)
                worker.stdin.write(reply)
                worker.stdin.flush()
            elapsed = perf_counter() - first
            worker.stdin.close()
            require(worker.stdout.read() == audit.digest(), "Worker did not receive the same observations")
            require(worker.wait() == 0, "Probe worker failed")
        finally:
            if not worker.stdin.closed:
                worker.stdin.close()
    require(obj.state.evaluations == limit, "Evaluation count")
    return dict(
        case_id=key,
        part=row["part"],
        calls=limit,
        trajectory=h.hexdigest(),
        bridge_seconds=elapsed,
        total_seconds=perf_counter() - start,
        mean_microseconds=elapsed * 1e6 / limit,
        isolated=isolated,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path)
    p.add_argument("--docker", action="store_true")
    a = p.parse_args()
    for n in [16, 64, 100, 625]:
        for k in [0, 1, 2**n - 1, 2 ** (n - 1)]:
            packed = (k << (-n % 8)).to_bytes((n + 7) // 8, "big")
            require(unpack(packed, n) == list(map(int, format(k, f"0{n}b"))), "Bit order")
    cases = [probe(i, False) for i in [1, 55]]
    if a.docker:
        for r in list(cases):
            other = probe(int(r["case_id"].split("/i")[1]), True)
            require(other["trajectory"] == r["trajectory"], "Transport changed values")
            cases.append(other)
    publish(
        dict(
            test_data_transfer_per_complete_budget=bytes_needed(),
            runs=cases,
            probe=digest(PROBE),
            model_calls=0,
            fresh_test_calls=0,
        ),
        a.out,
    )


if __name__ == "__main__":
    main()
