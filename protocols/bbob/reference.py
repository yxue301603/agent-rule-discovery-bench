"""Independent parity check using the original COCO example source files."""
from __future__ import annotations

import argparse
from contextlib import chdir
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

if __package__:
    from .run import EXPERIMENT_REV, require, verify_raw
else:
    from run import EXPERIMENT_REV, require, verify_raw

SOURCE_URL = f"https://raw.githubusercontent.com/numbbo/coco-experiment/{EXPERIMENT_REV}/build/python/example"
DIGESTS = {
    "example_experiment_complete.py": "f0a1ddc7bbdddbc7d0d43e3f9519834b5bc1354cb782e069a3a4d92590af8436",
    "example_experiment_simple.py": "bf72863e45b582fd02ce3625431777795f37daa3e4a81347c5e8966fc77534a0",
    "mkl_bugfix.py": "1d51daa0957bd3c07dfbb09b3b3bcdc7cb3ec292fd647a4372c950c3b7ce47b7",
}


def checked(name, data):
    require(hashlib.sha256(data).hexdigest() == DIGESTS[name], f"source hash mismatch: {name}")
    return data


def fetch(sources):
    sources.mkdir(parents=True, exist_ok=True)
    for name in DIGESTS:
        target = sources / name
        if target.exists():
            checked(name, target.read_bytes())
            continue
        for attempt in range(3):
            try:
                with urllib.request.urlopen(f"{SOURCE_URL}/{name}", timeout=30) as stream:
                    data = checked(name, stream.read())
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        with target.open("xb") as f:
            f.write(data)


def stage(source):
    """Explicit year, replay the recorded RNG, skip only the final plot invocation."""
    begin = 'cocoex.Suite(suite_name, "",'
    require(source.count(begin) == 1 and source.count("### post-process data") == 1
            and source.count("### go") == 1, "unexpected reference layout")
    code = source.split("### post-process data")[0]
    code = code.replace(begin, 'cocoex.Suite(suite_name, "year: 2023",')
    code = code.replace("import cocopp  # post-processing module", "# skip plot-only import")
    return code.replace("### go", """### restore experiment RNG before launching
import json
import numpy as np
with open("rng.json", "r") as f:
    kind, keys, pos, cached, value = json.load(f)
np.random.set_state((kind, np.array(keys, dtype=np.uint32), pos, cached, value))
### go""")


def compare(output, work):
    base = output / "exdata"
    ref = work / "exdata"
    files = {p.relative_to(base) for p in base.rglob("*") if p.is_file()}
    other = {p.relative_to(ref) for p in ref.rglob("*") if p.is_file()
             and p.name not in {"parameters.pydat", "final_conditions.pydict"}}
    require(len(files) == 600 and files == other, "mismatched observer file lists")
    for name in sorted(files):
        require((base / name).read_bytes() == (ref / name).read_bytes(), f"mismatch in {name}")
    return len(files)


def check(sources, output, work):
    with chdir(output):
        totals, _, _ = verify_raw()
    solver = totals["solver"]
    require(solver in ("random-search", "nelder-mead"), "no upstream oracle for custom optimizers")
    filename = ("example_experiment_complete.py" if solver == "random-search" else
                "example_experiment_simple.py")
    source = checked(filename, (sources / filename).read_bytes()).decode("utf-8")
    bugfix = checked("mkl_bugfix.py", (sources / "mkl_bugfix.py").read_bytes())
    work.mkdir(parents=True, exist_ok=False)
    (work / filename).write_text(stage(source), encoding="utf-8")
    (work / "mkl_bugfix.py").write_bytes(bugfix)
    (work / "rng.json").write_bytes((output / "rng.json").read_bytes())
    args = [sys.executable, "-E", "-s", "-B", filename]
    if solver == "random-search":
        args.append("1")
    with (work / "progress.txt").open("xb") as log:
        subprocess.run(args, cwd=work, stdout=log, check=True)
    totals.update(upstream_source=filename, upstream_sha256=DIGESTS[filename],
                  revision=EXPERIMENT_REV, matching_observer_files=compare(output, work))
    with (work / "parity.json").open("x", encoding="utf-8") as f:
        json.dump(totals, f, indent=2)
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for op in ("fetch", "check"):
        cmd = commands.add_parser(op)
        cmd.add_argument("--sources", type=Path, required=True)
        if op == "check":
            cmd.add_argument("--output", type=Path, required=True, help="existing run/collect output")
            cmd.add_argument("--work", type=Path, required=True, help="new reference directory")
    args = parser.parse_args()
    if args.command == "fetch":
        fetch(args.sources)
    else:
        check(args.sources.resolve(), args.output.resolve(), args.work.resolve())
