"""Minimal offline reproduction path for the two priority reference examples.

No provider calls. The default only prints commands. --run needs an unused
output location under HOME; it does not adopt an experimental design.
"""

import argparse
import os
from pathlib import Path
import shlex
import subprocess

from transfer_review.checks.common import REPO, require
from transfer_review.plan import read, verify
from .acceptance import materials
from .cycle import execute
from .delivery import validate
from .projections import check
from .workload import workload


def recipe(home, scope):
    cache = home / "bench-cache"
    base = home / "bench-results"

    def cmd(py, module, *args):
        return [str(home / "bench-env" / py / "bin/python"), "-B", "-m", module, *map(str, args)]

    result = []
    if scope in ("shared", "both"):
        result.extend(
            [
                cmd("tools", "preflight.projections", "--home", home, "--out", base / "materials"),
                cmd("tools", "preflight.inspect_fit", "--home", home, "--out", base / "fit-recheck.json"),
                cmd(
                    "tools", "preflight.acceptance", "materials", "--home", home, "--out", base / "ac-draft"
                ),
                cmd(
                    "tools",
                    "preflight.workload",
                    "--out",
                    base / "workload.json",
                    "--csv",
                    base / "工作量.csv",
                ),
            ]
        )
    if scope in ("macro", "both"):
        result.extend(
            [
                cmd(
                    "macro",
                    "transfer_review.checks.macro",
                    "--upstream",
                    cache / "macro/upstream",
                    "--out",
                    base / "host/macro.json",
                ),
                cmd(
                    "macro",
                    "preflight.bridge",
                    "macro",
                    "--cache",
                    cache,
                    "--out",
                    base / "bridge-macro-offline",
                ),
                cmd(
                    "tools", "preflight.delivery", "macro", "--home", home, "--out", base / "chain-macro-v3"
                ),
                cmd(
                    "macro", "preflight.acceptance", "macro", "--home", home, "--out", base / "accept-macro"
                ),
            ]
        )
    if scope in ("bbob", "both"):
        result.extend(
            [
                cmd(
                    "bbob",
                    "preflight.bbob_replay",
                    "--cache",
                    cache / "bbob-index",
                    "--out",
                    base / "coco-grid",
                ),
                cmd(
                    "bbob",
                    "preflight.bbob_feedback",
                    "--cache",
                    cache,
                    "--run",
                    base / "coco-grid",
                    "--out",
                    base / "bbob-dev-curves.json",
                ),
                cmd("bbob", "preflight.bbob_panel", "mac", "--home", home, "--out", base / "bbob-panel"),
                cmd("bbob", "preflight.acceptance", "bbob", "--home", home, "--out", base / "accept-bbob"),
            ]
        )
    if scope == "both":
        result.append(
            cmd("tools", "preflight.trace_check", "--home", home, "--out", base / "trace-reference")
        )
    return result


def verify_subset(home, scope):
    verify()
    base = home / "bench-results"
    proposals = materials(home, base / "ac-draft", verify=True)
    result = {"review_materials": len(proposals["prompts"])}
    if scope in ("shared", "both"):
        result["inputs"] = check(home, base / "materials")
        require(
            read(base / "fit-recheck.json")["materials"] == result["inputs"]
            and read(base / "workload.json") == workload(),
            "Unexpected Fit or sizing evidence",
        )
    if scope in ("macro", "both"):
        validate("macro", base, base / "chain-macro-v3/bridge")
    for task in ["macro", "bbob"]:
        if scope in (task, "both"):
            report = execute(
                home, task, base / ("accept-" + task), check_only=True, prepared=True, ac_reference=True
            )
            result[task] = report["callback_match"]["matching_records"]
    if scope == "both":
        from .trace_check import review

        result["proposals_rebuilt"] = review(home, base / "trace-reference", verify=True)["macro"][
            "proposals"
        ]
    return result


def run(home, scope):
    base = home / "bench-results"
    cache = home / "bench-cache"
    if scope in ("shared", "both"):
        require(not base.exists() or not any(base.iterdir()), "Start in a separate home with no output")
    else:
        materials(home, base / "ac-draft", verify=True)
    commands = recipe(home, scope)
    for command in commands:
        path = Path(command[command.index("--out") + 1])
        require(not path.exists(), "Output exists: " + str(path))
    verify()
    base.mkdir(parents=True, exist_ok=True)
    (base / "host").mkdir(exist_ok=True)
    env = {
        k: os.environ[k]
        for k in ("HOME", "PATH", "TMPDIR", "LANG", "LC_ALL", "DOCKER_HOST", "DOCKER_CONTEXT")
        if k in os.environ
    }
    env.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        MPLBACKEND="Agg",
        MPLCONFIGDIR=str(cache / "mpl"),
        XDG_CACHE_HOME=str(cache / "xdg"),
    )
    for command in commands:
        print("Offline:", command[3], flush=True)
        subprocess.run(command, cwd=REPO, env=env, check=True)
    return verify_subset(home, scope)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("scope", choices=("shared", "macro", "bbob", "both"))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="Run only the fixed non-Test examples")
    mode.add_argument("--verify", action="store_true", help="Only verify local records")
    a = p.parse_args()
    home = a.home.resolve()
    if a.run or a.verify:
        print((run if a.run else verify_subset)(home, a.scope))
    else:
        print("Preview only. No execution, payment or Test.")
        for command in recipe(home, a.scope):
            print(shlex.join(command))
