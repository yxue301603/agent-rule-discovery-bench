"""Get earlier public IOHprofiler archives, verifying the exact historical blobs."""

import argparse
from hashlib import sha1
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

HISTORY = {
    "b424da907f8d061612f7a7eccc0190c5aa66531e": ("4ab3835e27d5a5af99967edd9c3b4c79b0e7bcd6", 9736606),
    "5456073dca24564dc7f237d164c2d87bb3c0b561": ("9170ecf721eaaf2b5cb20f615aff9b3d354e754a", 8766218),
}


def verify(path, expected, size):
    if not path.is_file() or path.stat().st_size != size:
        return False
    return sha1(f"blob {size}\0".encode() + path.read_bytes()).hexdigest() == expected


def acquire(out, fetch):
    for commit, (blob, sz) in HISTORY.items():
        dest = out / ("history-" + commit[:7] + ".rds")
        if not verify(dest, blob, sz):
            if not fetch:
                raise ValueError(f"Missing exact source {commit}")
            with TemporaryDirectory(prefix="ioh-download-", dir=out) as tmp:
                new = Path(tmp) / "history.rds"
                existing = out / f"ioh-{commit}.rds"
                if verify(existing, blob, sz):
                    new.write_bytes(existing.read_bytes())
                else:
                    url = "https://api.github.com/repos/IOHprofiler/IOHdata/git/blobs/" + blob
                    subprocess.run(
                        [
                            "curl",
                            "-fsSL",
                            "--connect-timeout",
                            "25",
                            "--max-time",
                            "1800",
                            "--speed-limit",
                            "256",
                            "--speed-time",
                            "120",
                            "--retry",
                            "3",
                            "--retry-all-errors",
                            "-H",
                            "Accept: application/vnd.github.raw+json",
                            url,
                            "-o",
                            str(new),
                        ],
                        check=True,
                    )
                if not verify(new, blob, sz):
                    raise ValueError("History blob mismatch")
                new.replace(dest)
        print(commit, blob, sz, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refs", type=Path, required=True)
    p.add_argument("--fetch", action="store_true")
    args = p.parse_args()
    acquire(args.refs, args.fetch)
