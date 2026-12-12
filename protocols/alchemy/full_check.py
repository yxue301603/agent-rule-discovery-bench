"""Run or re-audit every official reference and the trusted no-op fixture."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

if __package__:
    from . import assets, run
else:
    import assets, run

HERE = Path(__file__).resolve().parent


def entry(name, result):
    return {"name": name, **{k: result[k] for k in
            ("mean_episode_return", "standard_error_ddof1", "episodes_sha256")}}


def report(native, tests, records):
    return {
        "scope": "Offline engineering verification only. No model calls.",
        "source_commit": assets.REV, "source_zip_sha256": assets.ZIP_SHA256,
        "evaluation_data_sha256": assets.DATA_SHA256,
        "supplemental_events_sha256": assets.EVENTS_SHA256,
        "episodes_per_run": native.EPISODES, "trials_per_episode": native.TRIALS,
        "steps_per_trial": native.STEPS,
        "steps_per_run": native.EPISODES * native.TRIALS * native.STEPS,
        "tests": tests, "independently_rescored_runs": records,
    }


def audit(native, base, events, generate):
    records = []
    for name in (*native.REFERENCES, *native.SUPPLEMENTAL, "noop"):
        directory = base / name
        extra = events if name in native.SUPPLEMENTAL else None
        policy = HERE / "noop.py" if name == "noop" else None
        method = "policy" if policy else "reference"
        print(name, file=sys.stderr, flush=True)
        if generate:
            run.evaluate(native, argparse.Namespace(
                command=method, name=name, output=directory, events_archive=extra, file=policy))
        receipt = run.verify(native, directory, policy, extra)
        native.require(policy is not None or receipt["method"] == run.reference_method(native, name),
                       f"Unexpected event archive in {name}")
        records.append(entry(name, receipt))
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--events-archive", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="generate and audit results in a fresh directory")
    mode.add_argument("--input", type=Path, help="audit a complete existing directory without writing")
    args = parser.parse_args()
    assets.check_dependencies()
    assets.activate(args.cache)
    if __package__:
        from . import native
    else:
        import native
    base = args.output or args.input
    if args.output:
        native.require(not base.resolve().is_relative_to((args.cache / assets.RELEASE).resolve()),
                       "Output must be outside the upstream source")
        if base.exists():
            raise FileExistsError(base)
    expected = json.loads((HERE / "reference_checks.json").read_bytes())
    tests = subprocess.run(
        [sys.executable, "-B", str(HERE / "checks.py"), "--upstream",
         "--cache", str(args.cache), "--events-archive", str(args.events_archive)],
        check=True, stdout=subprocess.PIPE)
    observed = report(native, json.loads(tests.stdout),
                      audit(native, base, args.events_archive, args.output is not None))
    print(json.dumps(observed, allow_nan=False, indent=2))
    native.require(run.wire(observed) == run.wire(expected),
                   "Results differ from reference_checks.json")


if __name__ == "__main__":
    main()
