"""Inspect the isolated Mac environments, or rebuild missing components explicitly.

No provider calls, global software installation, credentials, scheduler or evaluations.
See README before opting into downloads. This only builds the dependency and input
layers. It does not fabricate the separate reference and verification reports.
"""

import argparse
from importlib.metadata import distributions
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from transfer_review.checks.common import REPO, digest, require
from transfer_review.plan import read
from .audit import INSPECT, VERSIONS

ROOT = Path(__file__).resolve().parent
LOCK = ROOT / "locks"
LINUX = {"alchemy": "3.11.18", "pbo": "3.11.18", "policy": "3.13.7"}
UPSTREAM = {
    "OASC": ("mlindauer/OASC_starterkit", "5fd779467000a106977449cd80db851827474ce5"),
    "ASlibScenario": ("mlindauer/ASlibScenario", "c785d4ae524dd0f4624d4092eea62a05ee2830d4"),
}


def command(*args, cwd=REPO):
    subprocess.run([str(arg) for arg in args], cwd=cwd, check=True)


def dependencies(home, install=False):
    env = home / "bench-env"
    cache = home / "bench-cache"
    for name, version in VERSIONS.items():
        root = env / name
        file = LOCK / f"macos-{name}.txt"
        if install and not root.exists():
            command("uv", "venv", "--python", version, root)
            command("uv", "pip", "install", "--python", root / "bin/python", "-r", file)
        v, packages = json.loads(subprocess.check_output([root / "bin/python", "-I", "-B", "-c", INSPECT]))
        require(
            version == v and file.read_text().splitlines() == packages,
            "Python environment differs: " + name,
        )
    for name, version in LINUX.items():
        root = cache / (name + "-linux") / "deps"
        file = LOCK / f"linux-{name}.txt"
        if install and not root.exists():
            command(
                "uv",
                "pip",
                "install",
                "--target",
                root,
                "--python-version",
                version,
                "--python-platform",
                "aarch64-unknown-linux-gnu",
                "--only-binary",
                ":all:",
                "-r",
                file,
            )
        actual = sorted([d.name + "==" + d.version for d in distributions(path=[str(root)])], key=str.lower)
        require(file.read_text().splitlines() == actual, "Linux environment differs: " + name)
    for name, root in [("clients", env / "clients"), ("clients-linux", cache / "clients-linux")]:
        files = ("package.json", "package-lock.json")
        if install and not root.exists():
            root.mkdir(parents=True)
            for file in files:
                shutil.copyfile(LOCK / name / file, root / file)
            options = ["--os=linux", "--cpu=arm64", "--libc=glibc"] if name.endswith("linux") else []
            command("npm", "ci", "--ignore-scripts", "--no-fund", "--no-audit", *options, cwd=root)
            if name == "clients":
                command("node", "node_modules/@anthropic-ai/claude-code/install.cjs", cwd=root)
        require(
            all(digest(LOCK / name / file) == digest(root / file) for file in files), "CLI lock changed"
        )
        for package, version in read(root / "package.json")["dependencies"].items():
            require(
                read(root / "node_modules" / package / "package.json")["version"] == version, "CLI version"
            )
    print("Verified six macOS interpreters, three Linux dependency trees and two pinned CLI installations.")


def inputs(home, install=False):
    env = home / "bench-env"
    cache = home / "bench-cache"
    extras = ["--fetch"] if install else []
    if install:
        command(
            env / "tools/bin/python",
            "-B",
            "-m",
            "preflight.fetch",
            "--cache",
            cache,
            "boptest",
            "hpob",
            "alchemy",
            "m4",
            "m4-holdout",
            "bbob-index",
        )
    for py, tasks in [
        ("tools", ["macro", "pbo", "aslib", "movielens", "nab", "boptest", "m4"]),
        ("bbob", ["bbob"]),
        ("alchemy", ["alchemy"]),
        ("hpob", ["hpob"]),
    ]:
        command(
            env / py / "bin/python",
            "-B",
            "-m",
            "transfer_review.prepare",
            "--cache",
            cache,
            "--tasks",
            *tasks,
            *extras,
        )
    if install:
        command(env / "tools/bin/python", "-B", "-m", "preflight.linux", cache / "bop-linux", "--fetch")
    for name, (repo, commit) in UPSTREAM.items():
        path = cache / "refs" / name
        if install and not path.exists():
            command("git", "clone", "--no-checkout", "https://github.com/" + repo + ".git", path)
            command("git", "-C", path, "checkout", "--detach", commit)
        require(
            subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"], text=True).strip() == commit,
            "Different ASlib upstream " + name,
        )
    from .audit import environments

    print("Original data sources verified", environments(home)["inputs"])


def images(home, install=False):
    for name, (arch, sha) in read(LOCK / "images.json").items():
        cmd = ["docker", "image", "inspect", name, "--format", "{{.Os}}/{{.Architecture}} {{.Id}}"]
        status = subprocess.run(cmd, capture_output=True, text=True)
        built = name.startswith("rule-bop:")
        if install and status.returncode:
            if built:
                command(
                    "docker",
                    "build",
                    "--network",
                    "none",
                    "--platform",
                    arch,
                    "-f",
                    ROOT / "Bop.Dockerfile",
                    "-t",
                    name,
                    home / "bench-cache/bop-linux",
                )
            else:
                pinned = name.split(":")[0] + "@" + sha
                command("docker", "pull", "--platform", arch, pinned)
                command("docker", "tag", pinned, name)
            status = subprocess.run(cmd, capture_output=True, text=True)
        require(not status.returncode, "Image unavailable: " + name)
        actual, v = status.stdout.split()
        require(actual == arch and (v == sha or built), "Different platform or image: " + name)
        print(name, arch, "same ID" if v == sha else "local rebuild, verify runtime separately")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument(
        "--install-missing", action="store_true", help="Opt in to fetching public dependencies and inputs."
    )
    p.add_argument(
        "--images", action="store_true", help="Also check the Docker daemon and six local images."
    )
    args = p.parse_args()
    if args.install_missing:
        require(
            (platform.system(), platform.machine()) == ("Darwin", "arm64"),
            "Installer targets Apple Silicon",
        )
        require(sys.version_info >= (3, 11), "Use Python 3.11 or newer")
    path = args.home.resolve()
    if not args.install_missing:
        from .audit import extracted_inputs

        extracted_inputs(path / "bench-cache")
    dependencies(path, args.install_missing)
    inputs(path, args.install_missing)
    if args.images:
        images(path, args.install_missing)


if __name__ == "__main__":
    main()
