"""Local callback bridge for reviewed programs, no model or test dispatcher."""

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from preflight.development import IMAGES
from transfer_review.checks.common import require
from transfer_review.review import encode, payload


@contextmanager
def worker(program, *, numeric=None, fit=None):
    """Only pass a newly projected, reviewed Fit input directory, never its parent."""
    payload(program)
    with TemporaryDirectory(prefix="local-policy-") as root:
        folder = Path(root)
        solver = folder / "submission.py"
        solver.write_bytes(program)
        folder.chmod(0o755)
        solver.chmod(0o444)
        entry = Path(__file__).with_name("worker.py").resolve()
        cmd = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--platform=linux/arm64",
            "-i",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user",
            "65534:65534",
            "--tmpfs",
            "/tmp:mode=1777",
            "-w",
            "/tmp",
            "-v",
            f"{entry}:/worker.py:ro",
            "-v",
            f"{solver}:/submission.py:ro",
        ]
        if fit is not None:
            require(
                fit.is_dir()
                and not fit.is_symlink()
                and all(x.is_file() and not x.is_symlink() for x in fit.iterdir()),
                "Fit files only",
            )
            cmd += ["-v", f"{fit.resolve()}:/fit:ro"]
        if numeric is not None:
            dep = numeric / "policy-linux/deps"
            require(dep.is_dir(), "Missing numerical libraries")
            cmd += ["-v", f"{dep.resolve()}:/deps:ro"]
        cmd += [IMAGES["numeric" if numeric else "core"], "python", "-I", "-B", "-u", "/worker.py"]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                require(proc.stdout.readline() == b'{"ready":true}\n', "Missing startup")

                def send(value):
                    proc.stdin.write(encode(value) + b"\n")
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    require(bool(line), "Missing reply")
                    return json.loads(line)

                yield send
            finally:
                proc.stdin.close()
            require(not proc.stdout.read() and proc.wait() == 0, "Unexpected output or exit")
