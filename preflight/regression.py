"""Run the local verification suites. No model requests and no experimental jobs."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from transfer_review.checks.common import REPO, digest, publish, require

MACRO = (
    "bboplace_geometry_repair",
    "context_io",
    "context_io_incumbent",
    "description",
    "experimenter",
    "space",
)


def suites(home, upstream):
    for name in ("transfer_review", "transfer", "protocols"):
        yield (
            name,
            "bbob" if name == "protocols" else "tools",
            REPO,
            ("unittest", "discover", "-v", "-s", name, "-t", "."),
        )
    yield (
        "extras",
        "bbob",
        REPO,
        ("unittest", "-v", "protocols.bbob.test_bbob", "protocols.database.test_database"),
    )
    yield "preflight", "tools", REPO, ("unittest", "-v", "preflight.test_preflight")
    if upstream:
        root = home / "bench-cache/macro/upstream"
        yield (
            "agentic_bbo",
            "macro",
            root,
            (
                "pytest",
                "-p",
                "no:cacheprovider",
                "-o",
                "addopts=",
                "-q",
                *(f"tests/test_{name}.py" for name in MACRO),
            ),
        )


def count(text, pytest=False):
    if pytest:
        m = re.search(r"^(\d+) passed(?:,| in )", text, re.MULTILINE)
        require(
            m and not re.search(r"[0-9]+ (skipped|xfailed|xpassed|failed|errors?)", text),
            "Unexpected pytest result",
        )
    else:
        m = re.search(r"^Ran (\d+) tests? in [0-9.]+s\s+OK\s*$", text, re.MULTILINE)
        require(m and " ... skipped" not in text, "Incomplete unittest result")
    return int(m[1])


def run(home, out, *, upstream=False):
    cache = home / "bench-cache"
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT")
        if k in os.environ
    }
    env.update(
        MPLBACKEND="Agg",
        MPLCONFIGDIR=str(cache / "mpl"),
        XDG_CACHE_HOME=str(cache / "xdg"),
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    out.mkdir(parents=True, exist_ok=False)
    records = {}
    for name, py, work, cmd in suites(home, upstream):
        path = home / "bench-env" / py / "bin/python"
        result = subprocess.run(
            [path, "-B", "-X", "utf8", "-m", *cmd],
            cwd=work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        logfile = out / (name + ".log")
        logfile.write_bytes(result.stdout)
        require(result.returncode == 0, f"{name} failed. Inspect {logfile}")
        n = count(result.stdout.decode(), name == "agentic_bbo")
        require(n > 0, "Empty test suite")
        records[name] = dict(passed=n, interpreter=py, log_sha256=digest(logfile))
        print(name, n, flush=True)
    summary = dict(
        suites=records,
        passed=sum(x["passed"] for x in records.values()),
        upstream_included=upstream,
        model_calls=0,
    )
    publish(summary, out / "summary.json")
    return summary


def checked_summary(home, out):
    """Read the local suite log files without executing any tests."""
    receipt = json.loads((out / "summary.json").read_bytes())
    require(receipt["model_calls"] == 0 and receipt["upstream_included"], "Missing upstream tests")
    expected = {}
    for name, py, _, _ in suites(home, True):
        logfile = out / (name + ".log")
        n = count(logfile.read_text(), name == "agentic_bbo")
        require(n > 0, "No executed tests")
        expected[name] = dict(passed=n, interpreter=py, log_sha256=digest(logfile))
    require(
        expected == receipt["suites"] and sum(x["passed"] for x in expected.values()) == receipt["passed"],
        "Test logs and totals differ",
    )
    return dict(total=receipt["passed"], by_suite={k: v["passed"] for k, v in expected.items()})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True, help="Write to a new directory")
    p.add_argument(
        "--upstream", action="store_true", help="Include AgenticBBO tests with a loopback server"
    )
    args = p.parse_args()
    data = run(args.home.resolve(), args.out.resolve(), upstream=args.upstream)
    print(json.dumps({k: v for k, v in data.items() if k != "suites"}))


if __name__ == "__main__":
    main()
