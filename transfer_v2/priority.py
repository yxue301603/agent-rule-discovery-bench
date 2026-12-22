"""Four isolated handoffs and per-query comparisons on archived Fit inputs.

No new objective calls. An exact action match is required before the reference
feedback is returned. The diagnostic verifies file loading, not scientific use.
"""

import argparse
import json
import math
from base64 import b64encode
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from preflight.bridge import CONTRACTS, program_io
from preflight.development import IMAGES
from preflight.fit_view import records, transcript
from transfer_review.checks.common import publish, require, rows
from transfer_review.plan import read
from transfer_review.review import label, payload, sha

from .feedback import aggregate, terminal_hits
from .prompts import prompts
from .rehearse import example


def read_summary(task, folder):
    """Recompute only the v2-approved Dev fields from host-verified records."""
    table = records(folder, task, "dev")
    if task == "macro":
        require(
            all(int(x["calls"]) == 200 and int(x["initial"]) == 50 for x in table),
            "Wrong macro opening or budget",
        )
        result = aggregate("macro", {r["case_id"]: float(r["composite"]) for r in table})
        require(
            math.isclose(
                result["composite"], read(folder / "summary.json")["native"]["composite"], rel_tol=1e-14
            ),
            "Recomputed composite",
        )
        return result
    require(
        task == "bbob" and all(0 < int(x["calls"]) <= int(x["limit"]) for x in table),
        "Wrong task or BBOB budget",
    )
    archived = read(folder / "dev-offer.json")
    require(archived["dispatched"] is False, "Historical curve already dispatched")
    return terminal_hits(rows(folder / "targets.csv"), archived["content"]["curves"])


def package(program, view):
    """Transport a byte-exact inventory through the legacy one-file bridge.

    The worker is alone in a fresh offline container. The source is executed
    only there. Directory names, hashes, scope, reviewer and role stay outside.
    """
    payload(program)
    require(
        len(dict(view.entries)) == len(view.entries) and all(label(name) for name, _ in view.entries),
        "Invalid entries",
    )
    encoded = {name: b64encode(raw) for name, raw in view.entries}
    wrapper = f"""from base64 import b64decode as _decode
from pathlib import Path as _Path

_dir = _Path("materials")
_dir.mkdir()
for _name, _content in {encoded!r}.items():
    _file = _dir / _name
    _file.write_bytes(_decode(_content,validate=True))
    _file.chmod(0o444)
_dir.chmod(0o555)
exec(compile(_decode({b64encode(program)!r},validate=True), "submission.py", "exec"),globals())
"""
    return wrapper.encode()


DIAGNOSTIC = b"""import hashlib, json, sys
from pathlib import Path
inventory = {f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in Path("materials").iterdir()}
print(json.dumps(inventory, sort_keys=True),file=sys.stderr,flush=True)
"""


@contextmanager
def replay_worker(cache, program):
    with TemporaryDirectory(prefix="handoff-") as name:
        root = Path(name)
        root.chmod(0o755)
        solver = root / "submission.py"
        solver.write_bytes(program)
        solver.chmod(0o444)
        log = root / "diagnostic.log"
        with (
            log.open("xb") as errors,
            program_io(
                IMAGES["numeric"], deps=cache / "policy-linux/deps", program=solver, errors=errors
            ) as (send, receive),
        ):
            yield send, receive, log


def replay_one(cache, view, task, opening, steps):
    source = (CONTRACTS / ("example_" + task + ".py")).read_bytes()
    body = package(DIAGNOSTIC + source, view)
    with replay_worker(cache, body) as (send, receive, log):
        send(opening)
        for step in steps:
            req = receive()
            if task == "macro":
                require(req == {"ask": step["config"]}, "Proposal differs before feedback")
                send({k: step[k] for k in ("hpwl", "elapsed_seconds")})
            else:
                require(req == {"ask": step["x"]}, "Point differs before feedback")
                send({k: step[k] for k in ("y", "evaluations", "final_target_hit")})
        end = receive()
        if task == "bbob" and set(end) == {"ask"} and len(steps) == opening["budget"]:
            send({"stop": True})
            end = receive()
        require(end == {"done": True}, "Unexpected extra action")
        inventory = json.loads(log.read_bytes().splitlines()[0])
        require(inventory == {k: sha(v) for k, v in view.entries}, "Different worker files")
    return len(steps)


def reference_folder(results, task, part):
    """A fresh v2 run may have no separate preflight transcript to reuse."""
    require(task in ("macro", "bbob") and part in ("fit", "dev"), "Training references only")
    old = results / f"separate-{task}-{part}"
    return old if old.is_dir() else results / ("v2-ref-" + task) / part


def check(cache, results):
    texts = prompts(cache)
    report = {}
    for task in ("macro", "bbob"):
        fit = reference_folder(results, task, "fit")
        dev = reference_folder(results, task, "dev")
        info = read_summary(task, dev)
        # Keep the historical host projection separate from mock candidate receipts.
        training = example(task, "claude", 1, texts[task + "/solve"])
        items = records(fit, task, "fit")
        # Reference traces only. Exercise both source seeds and all six dimensions.
        samples = {}
        for item in items:
            fields = item["case_id"].split("/")
            samples.setdefault(fields[-1] if task == "macro" else fields[1], item)
        require(len(samples) == (2 if task == "macro" else 6), "Opening coverage")
        replayed = {}
        for view, work in training.project().items():
            count = 0
            for row in samples.values():
                _, opening, steps = transcript(fit, cache, task, row)
                count += replay_one(cache, work, task, opening, steps)
            replayed[view] = count
            print(task, view, count, flush=True)
        report[task] = {
            "replayed_steps": replayed,
            "fresh_processes": 4 * len(samples),
            "dev_fields_checked": len(info),
            "candidate_feedback_dispatched": False,
        }
    return {"tasks": report, "model_calls": 0, "new_objective_calls": 0, "test_evaluations": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(check(args.cache.resolve(), args.results.resolve()), args.out)
