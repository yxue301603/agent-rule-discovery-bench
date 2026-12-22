"""Test the dated PBO host/solver boundary without any held-out function."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from transfer_review.checks.common import publish, require
from transfer_review.review import sha

from .pbo import Start, build, host
from .worker_io import worker

DUPLICATES = b"""n=0
count=0
def respond(message):
    global n,count
    if count==0:
        assert set(message)=={'length'}
        n=message['length']
    else:
        assert set(message)=={'value'}
        assert isinstance(message['value'],float)
    count+=1
    if count>3 and n!=16:
        return None
    return '0'*n
"""


def evaluate(proc, key, part, source):
    start = Start(proc, key, part)
    observation = {"length": start.n}
    try:
        with worker(source) as send:
            while start.used < start.cap:
                bits = send(observation)
                if bits is None:
                    break
                value = start.query(bits)
                observation = {"value": value}
        require(start.used > 0, "No evaluation for final value")
        return {
            "queries": start.used,
            "limit": start.cap,
            "best_external": start.external_best,
            "best_internal": start.internal_best,
            "first_hit": start.first_hit,
        }
    finally:
        start.close()


def check(refs):
    checks = []
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "ioh"
        build(refs, path)
        with host(path) as proc:
            for n in (16, 64, 100, 625):
                key = f"f01/n{n}/i2"
                before = perf_counter()
                result = evaluate(proc, key, "fit", DUPLICATES)
                require(result["queries"] == (25600 if n == 16 else 3), "Stopping behavior")
                checks.append(
                    {
                        "length": n,
                        "calls": result["queries"],
                        "limit": result["limit"],
                        "wall_seconds": perf_counter() - before,
                    }
                )
    return {
        "task": "pbo",
        "part": "fit",
        "program": sha(DUPLICATES),
        "fixture": "repeated zeros",
        "model_calls": 0,
        "test_evaluations": 0,
        "checks": checks,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(check(args.refs.resolve()), args.out)
