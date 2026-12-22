"""One native scenario per remaining non-Test building; no tuning or candidate controller."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from protocols.boptest import run
from transfer_review.checks.common import index, require, publish


def check(root, out, checked):
    parts = {r["group"]: r["part"] for r in index("boptest")}
    cases = run.schedule(root)
    require({c[0] for c in cases} == set(parts), "Building roster")
    points = {}
    for case in cases:
        if parts[case[0]] in ("fit", "dev") and case[0] not in checked:
            points.setdefault(case[0], case)
    out.mkdir(parents=True, exist_ok=True)
    for bld, case in points.items():
        path = run.case_file(out, case)
        if path.exists():
            run.validate(json.loads(path.read_bytes()), case)
            continue
        with TemporaryDirectory(prefix="boptest-") as work:
            Path(work, "version.txt").write_bytes((root / "version.txt").read_bytes())
            row = Path(work, "row.json")
            payload = json.dumps([str(root), case, str(row)])
            start = perf_counter()
            proc = subprocess.run(
                [sys.executable, str(Path(run.__file__).resolve()), "_worker", payload],
                cwd=work,
                capture_output=True,
            )
            if proc.returncode:
                raise RuntimeError(
                    f"{case}: " + (proc.stdout[-500:] + proc.stderr[-1500:]).decode(errors="replace")
                )
            rec = json.loads(row.read_bytes())
            run.validate(rec, case)
            rec["part"] = parts[bld]
            rec["wall_seconds"] = perf_counter() - start
            run.write(path, rec)
            print(bld, parts[bld], round(rec["wall_seconds"], 2), flush=True)
    result = run.summarize(root, list(points.values()), out)
    publish(
        dict(
            **result,
            fresh_test_calls=0,
            model_calls=0,
            scope="First native scenario in each sampled non-Test building, reference controller only",
        ),
        out / "summary.json",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--checked", nargs="*", default=[])
    a = p.parse_args()
    check(a.root.resolve(), a.out.resolve(), a.checked)
