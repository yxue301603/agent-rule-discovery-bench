"""Runs only in the offline container. A new process for each native unit."""

import json
import os
import runpy
import sys
from pathlib import Path


def emit(obj):
    sys.__stdout__.write(json.dumps(obj, allow_nan=False, separators=(",", ":")) + "\n")
    sys.__stdout__.flush()


def run():
    # The submitter never sees phase, arm, benchmark indices, paths to host data
    # or model credentials. No temporal state crosses native reset boundaries.
    if any(
        v in os.environ
        for v in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DSH_API_KEY", "DEEPSEEK_API_KEY", "CODEX_HOME")
    ):
        raise RuntimeError("Unexpected model environment")
    if {p.parent.name for p in Path("/sys/class/net").glob("*/flags") if int(p.read_text(), 16) & 1} != {
        "lo"
    }:
        raise RuntimeError("Expected an offline worker")
    if any(Path(p).exists() for p in ("/source", "/native", "/out", "/var/run/docker.sock")):
        raise RuntimeError("Unexpected mount")
    sys.path.insert(0, "/deps")
    sys.stdout = sys.stderr
    submit = runpy.run_path("/submission.py")["respond"]
    emit({"ready": True})
    for row in sys.stdin.buffer:
        emit(submit(json.loads(row)))


if __name__ == "__main__":
    run()
