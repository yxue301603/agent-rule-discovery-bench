"""Stage the released BOPTEST Linux lock on a Mac for an offline Docker build."""

import argparse
import re
import tarfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from transfer_review.checks.common import REPO
from .fetch import download, verify

BASE = REPO / "protocols" / "boptest"
MAMBA = "micromamba-2.10.0-0.tar.bz2"
MAMBA_SHA = "9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b"


def materials(root):
    yield root / MAMBA, "https://conda.anaconda.org/conda-forge/linux-64/" + MAMBA, MAMBA_SHA
    compat = (BASE / "compat.sh").read_text()
    for part in re.findall(r"(?:universe|main)/[\w./~+-]+\.deb", compat):
        file = Path(part).name
        sha = re.search(r"([0-9a-f]{64})  " + re.escape(file), compat)[1]
        mirror = (
            "https://snapshot.ubuntu.com/ubuntu/20260301T000000Z"
            if file.startswith("libquadmath0_")
            else "https://archive.ubuntu.com/ubuntu"
        )
        yield root / file, mirror + "/pool/" + part, sha
    for raw in (BASE / "linux-64.txt").read_text().splitlines():
        if raw.startswith("https://conda.anaconda.org/conda-forge/"):
            url, sha = raw.split("#")
            yield root / "pkg" / Path(url).parent.name / Path(url).name, url, sha


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--fetch", action="store_true")
    args = p.parse_args()
    jobs = list(materials(args.root))
    if len(jobs) != 78:
        raise ValueError("Unknown Linux lock")
    if args.fetch:
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(download, jobs))
    for dest, _, sha in jobs:
        verify(dest, sha)
    with tarfile.open(args.root / MAMBA) as src:
        binary = src.extractfile("bin/micromamba").read()
    path = args.root / "micromamba"
    if not path.exists():
        with path.open("xb") as f:
            f.write(binary)
    if path.read_bytes() != binary:
        raise ValueError("Changed micromamba")
    path.chmod(0o755)
    # Keep no network dependency at image build time.
    data = ["@EXPLICIT"] + [
        "file:///assets/" + dest.relative_to(args.root).as_posix() + "#" + sha
        for dest, _, sha in jobs
        if dest.parent.parent == args.root / "pkg"
    ]
    if len(data) != 75:
        raise ValueError("Unexpected explicit lock")
    (args.root / "offline.txt").write_text("\n".join(data) + "\n")
    print("Verified all 74 Linux packages, micromamba and 3 Ubuntu compatibility libraries")


if __name__ == "__main__":
    main()
