"""Optional clean rebuild from previously downloaded, locked sources on Apple Silicon.

Installs into a temporary directory. Does not touch prepared runtimes or run
any model. Public Python/npm downloads are possible unless caches are primed.
"""

import argparse
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from protocols.alchemy import assets
from transfer_review.checks.common import REPO, digest, publish, require
from .fetch import downloads
from .linux import materials
from .bootstrap import UPSTREAM
from .audit import environments


def stage(source, destination):
    # Rebuild all three extracted trees, including the RAR unpack step. The
    # inputs themselves were separately fetched and checked on this machine.
    names = ("boptest", "hpob", "alchemy", "m4", "m4-holdout", "bbob-index")
    inputs = {Path(group) / piece for group in names for piece, _, _ in downloads(group)}
    inputs.update(
        [Path("macro/agentic.zip"), Path("nab/nabsrc.zip"), Path("movielens/ml-100k-selection.zip")]
    )
    from transfer_review.checks.folds import INPUTS

    inputs.update(Path("aslib") / file for file in INPUTS)
    inputs.update(x.relative_to(destination) for x, _, _ in materials(destination / "bop-linux"))
    for name in sorted(inputs):
        target = destination / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source / name, target)
    for name in UPSTREAM:
        src = source / "refs" / name
        dst = destination / "refs" / name
        subprocess.run(
            ["git", "clone", "--quiet", "--local", "--no-hardlinks", "--no-checkout", src, dst], check=True
        )
        subprocess.run(["git", "-C", dst, "checkout", "--quiet", "--detach", UPSTREAM[name][1]], check=True)
    require(
        not any(
            path.exists()
            for path in (
                destination / "macro/upstream",
                destination / "alchemy/cache" / assets.RELEASE,
                destination / "m4/submission-Naive2.csv",
            )
        ),
        "Unexpected unstaged source",
    )
    return len(inputs)


def run(home, offline=False):
    with TemporaryDirectory(prefix="verify-rebuild-") as temp:
        where = Path(temp)
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL") if k in os.environ}
        env["PATH"] = str(home / "bench-env/bin") + os.pathsep + env["PATH"]
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["UV_LINK_MODE"] = "copy"
        if offline:
            env.update(UV_OFFLINE="1", npm_config_offline="true")
        cache = where / "bench-cache"
        n = stage(home / "bench-cache", cache)
        print("Verified source copies staged:", n, flush=True)
        args = [sys.executable, "-B", "-m", "preflight.bootstrap", "--home", str(where)]
        subprocess.run([*args, "--install-missing"], env=env, cwd=REPO, check=True)
        subprocess.run(args, env=env, cwd=REPO, check=True)
        for root, parts in [("bench-env", ["clients"]), ("bench-cache", ["clients-linux"])]:
            for part in parts:
                kit = where / root / part
                require(
                    digest(kit / "package-lock.json") == digest(home / root / part / "package-lock.json"),
                    "Inconsistent CLI lock",
                )
        return dict(
            inputs_staged=n,
            fresh_interpreters=True,
            clean_extraction=True,
            cache_only=offline,
            environment=env_summary(where),
            model_calls=0,
            test_runs=0,
            docker_rebuilt=False,
        )


def env_summary(folder):
    info = environments(folder)
    return {key: info[key] for key in ("inputs", "python", "linux_lock_files", "cli_offline_packages")}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--offline", action="store_true", help="Use only package-manager caches")
    a = p.parse_args()
    require(not a.out.exists(), "Specify a new report")
    publish(run(a.home.resolve(), a.offline), a.out)
