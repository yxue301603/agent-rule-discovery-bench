"""Host-only, dated PBO adapter. Exercise every Fit/Dev start with fixed probes."""

import argparse
import subprocess
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from preflight.ioh_xdr import TARGETS
from preflight.legacy import RELEASES
from transfer_review.checks.common import publish, require
from transfer_review.review import encode, sha

from .feedback import aggregate, number
from .pbo_source import RELEASE, check_existing
from .plan import limits


def build(refs, path):

    check_existing(refs)
    src = refs / RELEASE / "src"
    inc = (
        "Template",
        "Problems",
        "Suites",
        "Problems/common_used_functions",
        "Problems/BBOB/bbob_common_used_functions",
    )
    cmd = [
        "clang++",
        "-std=c++11",
        "-O2",
        *["-I" + str(src / p) for p in inc],
        str(Path(__file__).with_name("pbo_oracle.cpp")),
        str(src / "Template/IOHprofiler_common.cpp"),
        str(src / "Problems/BBOB/bbob_common_used_functions/coco_transformation.cpp"),
        "-o",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-2500:])


class Start:
    """The host owns the process. Only send n and query()'s return value over the wire."""

    def __init__(self, proc, key, split):
        budget = limits("pbo", split)
        require(key in budget, "Not a registered training start")
        self.proc = proc
        self.f, self.n, self.i = (int(token[1:]) for token in key.split("/"))
        self.cap = budget[key]
        self.target = TARGETS[self.n][self.f - 1] if self.n in TARGETS else None
        self.first_hit = self.internal_best = self.external_best = None
        self.used = 0
        self.proc.stdin.write(f"{self.f} {self.n} {self.i}\n")

    def query(self, bits):
        require(
            self.used < self.cap
            and type(bits) is str
            and len(bits) == self.n
            and set(bits) <= {"0", "1"},
            "Bit string or budget",
        )
        self.proc.stdin.write(bits + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline().split()
        require(len(line) == 3 and int(line[0]) == self.used + 1, "Upstream counter")
        external, internal = [number(float(x)) for x in line[1:]]
        self.used += 1
        if self.internal_best is None or internal > self.internal_best:
            self.internal_best = internal
        if self.external_best is None or external > self.external_best:
            self.external_best = external
        if self.target is not None and internal >= self.target and self.first_hit is None:
            self.first_hit = self.used
        return external

    def close(self):
        self.proc.stdin.write("-\n")
        self.proc.stdin.flush()
        self.proc = None


@contextmanager
def host(path):
    with subprocess.Popen([str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        try:
            yield proc
        finally:
            proc.stdin.close()
            require(proc.wait() == 0, "Dated PBO worker failed")


def probe(refs):
    count = Counter()
    scores = {}
    recorded = []
    with TemporaryDirectory() as tmp:
        exe = Path(tmp) / "pbo"
        build(refs, exe)
        with host(exe) as proc:
            for part in ("fit", "dev"):
                for key in limits("pbo", part):
                    start = Start(proc, key, part)
                    n = start.n
                    observed = []
                    for bits in ("0" * n, "1" * n, ("01" * n)[:n]):
                        observed.append(start.query(bits))
                    require(start.used == 3 and start.external_best == max(observed), "Counters")
                    if start.i == 1:
                        require(start.internal_best == start.external_best, "Identity instance")
                        if start.f == 12:
                            require(start.internal_best == int(0.9 * n), "F12 dated variant")
                    if start.f == 1 and start.i == 1:
                        require(observed == [0, n, n // 2], "OneMax identity")
                    count[part] += start.used
                    count["different_best_values"] += int(start.external_best != start.internal_best)
                    recorded.append((key, observed, start.internal_best, start.first_hit))
                    if part == "dev":
                        scores[key] = start.internal_best
                    start.close()
    require(len(recorded) == 704 and count["different_best_values"] > 0, "Coverage")
    # Check the reducer shape only. A three-query probe is not a Dev submission.
    require(set(aggregate("pbo", scores)) == {"n64_hit", "n625_hit"}, "PBO projection")
    return {
        "source": RELEASES[RELEASE][1],
        "starts": len(recorded),
        "diagnostic_calls": dict(count),
        "fixture_sha256": sha(encode(recorded)),
        "test_evaluations": 0,
        "model_calls": 0,
        "full_budget": False,
        "feedback_dispatched": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(probe(args.refs), args.out)
