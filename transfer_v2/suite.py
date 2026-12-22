"""Print the offline reference commands. --run executes only these fixed probes.

No download, live model, test evaluator or credential setup. The two slow
reference jobs create new Fit and Dev records in their own output directories.
"""

import argparse
import shlex
import subprocess
from pathlib import Path

from transfer_review.checks.common import REPO, require

from .bop import buildings


def commands(home, out):
    """Ordered, shell-free argv lists. Each command can also be run on its own."""
    env = home / "bench-env"
    cache = home / "bench-cache"
    refs = cache / "refs"
    jobs = {}

    def add(name, module, *args, python="tools"):
        require(name not in jobs, "Repeated step")
        jobs[name] = [str(env / python / "bin/python"), "-B", "-m", module, *map(str, args)]

    def report(name, module=None, *args, python="tools"):
        add(
            name,
            "transfer_v2." + (module or name),
            *args,
            "--out",
            out / ("v2-" + name + ".json"),
            python=python,
        )

    add("environment", "preflight.bootstrap", "--home", home, "--images")
    add("sources", "transfer_v2.pbo_source", "--refs", refs)
    add("tests", "unittest", "discover", "-s", "transfer_v2", "-t", ".")
    add("kit", "transfer_v2", "prepare", "--cache", cache, "--out", out / "v2-kit")
    add("rehearse", "transfer_v2", "rehearse", "--cache", cache)
    add("transport", "transfer_v2.transport", "--cache", cache, "--out", out / "v2-transport")
    for task in ("macro", "bbob"):
        add(
            task,
            "transfer_v2.reference",
            task,
            "--home",
            home,
            "--out",
            out / ("v2-ref-" + task),
            python=task,
        )
    report("priority", None, "--cache", cache, "--results", out)
    report("alchemy", None, "--cache", cache)
    for name in ("pbo", "pbo-wire", "pbo-fast"):
        report(name, {"pbo-wire": "pbo_worker", "pbo-fast": "pbo_fast"}.get(name), "--refs", refs)
    report("hpob-direct", "hpob", "--data", cache / "hpob", python="hpob")
    report("hpob-worker", "hpob_worker", "--cache", cache, python="hpob")
    report("bop-wire", "bop_control", "--cache", cache)
    for building in sorted(buildings()):
        add(
            "bop-" + building,
            "transfer_v2.bop",
            "--cache",
            cache,
            "--building",
            building,
            "--out",
            out / "v2-bop",
        )
    report("nab", None, "--cache", cache)
    report("aslib", None, "--cache", cache, python="aslib")
    for task in ("movielens", "m4"):
        report(task, "prediction", task, "--cache", cache)
    add(
        "verify",
        "transfer_v2",
        "verify-local",
        "--cache",
        cache,
        "--results",
        out,
        "--out",
        out / "v2-verified.json",
    )
    return jobs


def run(home, out, *, only=None, execute=False):
    jobs = commands(home, out)
    if only is not None:
        require(
            len(only) == len(set(only)) and only and set(only) <= jobs.keys(),
            "Choose one or more distinct step names from the printed plan",
        )
    if execute and only is None:
        require(
            not out.exists() or (out.is_dir() and not any(out.iterdir())),
            "Choose a new output directory for the full suite",
        )
    for name, argv in jobs.items():
        if only is not None and name not in only:
            continue
        print("#", name, flush=True)
        print(shlex.join(argv), flush=True)
        if execute:
            subprocess.run(argv, check=True, cwd=REPO)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home", type=Path, default=REPO.parent, help="Parent of bench-env and bench-cache"
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="New results folder, outside the checkout"
    )
    parser.add_argument("--only", nargs="+", help="Selected step names. Dependencies must already exist")
    parser.add_argument(
        "--run", action="store_true", help="Run the printed offline commands sequentially"
    )
    args = parser.parse_args()
    run(args.home.resolve(), args.out.resolve(), only=args.only, execute=args.run)
