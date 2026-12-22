"""Retry pinned downloads without changing the data or using a model service."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import time
import shutil
from urllib.request import urlopen
from http.client import HTTPException

from protocols.boptest import run as bop
from protocols.alchemy import assets as al
from protocols.hpob import run as hp
from transfer_review import prepare as prep
from transfer_review.checks.m4 import PERIODS, REFERENCE_SHA
from transfer_review.checks.common import index, digest


def downloads(name):
    if name == "boptest":
        for key, oid in bop.FILES.items():
            yield key, bop.BASE + key, "git:" + oid
    elif name == "m4" or name == "m4-holdout":
        side = "Train" if name == "m4" else "Test"
        base = f"{prep.RAW}Mcompetitions/M4-methods/{prep.M4_REV}/"
        expected = {r["input"].split("/")[-1]: r["sha256"] for r in index("sources")}
        for freq in PERIODS:
            path = freq + side + ".csv"
            yield path, f"{base}Dataset/{side}/{freq}-{side.lower()}.csv", expected[path]
        if name == "m4":
            yield "submission-Naive2.rar", base + "Point%20Forecasts/submission-Naive2.rar", prep.M4_RAR
    elif name == "alchemy":
        yield "dm_alchemy.zip", al.URL, al.ZIP_SHA256
        yield "agent_events.tar.gz", al.EVENTS_URL, al.EVENTS_SHA256
    elif name == "hpob":
        for path, sha in (hp.FILES | hp.SPLITS).items():
            yield path, (hp.DATA if path.endswith(".json") else hp.SOURCE) + path, sha
    elif name == "bbob-index":
        from protocols.bbob import index_cache as catalog

        for group, sha in catalog.SHA256.items():
            path = (Path(group) / catalog.FILENAME).as_posix()
            yield path, catalog.RAW + "/" + path, sha
    else:
        raise ValueError(name)


def verify(p, expected):
    if expected.startswith("git:"):
        h = hashlib.sha1(f"blob {p.stat().st_size}\0".encode())
        with p.open("rb") as f:
            for block in iter(lambda: f.read(1024**2), b""):
                h.update(block)
        actual = "git:" + h.hexdigest()
    else:
        actual = digest(p)
    if actual != expected:
        raise ValueError(f"Unexpected file digest for {p.name}, got {actual}")


def download(entry):
    p, url, expected = entry
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        with tempfile.TemporaryDirectory(dir=p.parent) as tmp:
            partial = Path(tmp) / "file"
            for attempt in range(5):
                try:
                    with urlopen(url, timeout=60) as response, partial.open("wb") as out:
                        if not response.geturl().startswith("https://"):
                            raise ValueError("Insecure redirect")
                        shutil.copyfileobj(response, out, 1024 * 512)
                    verify(partial, expected)
                    break
                except (OSError, HTTPException) as exc:
                    print("retry", p.name, type(exc).__name__, flush=True)
                    if attempt == 4:
                        subprocess.run(
                            [
                                "curl",
                                "-q",
                                "--proto",
                                "=https",
                                "--proto-redir",
                                "=https",
                                "-fsSL",
                                "--retry",
                                "2",
                                "--retry-all-errors",
                                "--connect-timeout",
                                "30",
                                "--speed-limit",
                                "1024",
                                "--speed-time",
                                "60",
                                "--output",
                                str(partial),
                                url,
                            ],
                            check=True,
                        )
                    else:
                        time.sleep(2**attempt)
            verify(partial, expected)
            try:
                os.link(partial, p)
            except FileExistsError:
                verify(p, expected)
    verify(p, expected)
    print("verified", p.parent.name, p.name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument(
        "tasks", nargs="+", choices=("boptest", "m4", "m4-holdout", "alchemy", "hpob", "bbob-index")
    )
    args = parser.parse_args()
    jobs = [(args.cache / name / key, url, sha) for name in args.tasks for key, url, sha in downloads(name)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(download, jobs))
    if "m4" in args.tasks:
        folder = args.cache / "m4"
        out = folder / "submission-Naive2.csv"
        if not out.exists():
            prep.unpack_reference(folder / "submission-Naive2.rar", out, REFERENCE_SHA)
        verify(out, REFERENCE_SHA)
