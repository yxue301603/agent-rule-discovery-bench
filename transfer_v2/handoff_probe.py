"""Run only known, synthetic handoff bytes in fresh network-disabled workers.

No real task data, CLI, credentials, model, score, or Test. These toy modules
exercise file visibility and refitting, not the quality of a learned relation.
"""

import argparse
from pathlib import Path

from transfer_review.checks.common import publish, require
from transfer_review.review import sha

from .handoff import BOUNDARIES
from .panel import Panel
from .plan import KEYS, VIEWS
from .rehearse import example
from .worker_io import worker

COMMON = b"synthetic-handoff-example"
DEPS = b"standard library"
CALLBACK = b"""from pathlib import Path
import hashlib, runpy

paths = sorted(Path("materials").iterdir())
files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
helpers = [runpy.run_path(str(p)) for p in paths]
reader = next((m["read_value"] for m in helpers if "read_value" in m), None)
estimate = next((m["estimate"] for m in helpers if "estimate" in m), None)

def respond(row):
    inputs = reader(row) if reader else row
    value = estimate(inputs["history"], inputs["x"]) if estimate else None
    return dict(files=files, read=reader is not None, value=value)
"""
INPUTS = ({"history": [1, 3], "x": 2}, {"history": [4, 10], "x": 2})
EXPECTED = {
    "structure": (4, 12),
    "dynamics": (7, 14),
    "performance": (-3, 4),
    "refit": (2, 7),
}


def probe(*, run=False):
    rows = {}
    checked = 0
    for task in KEYS:
        panel = Panel(task, public_text=COMMON, protocol=b"synthetic probe")
        slot = ("codex", 1)  # Inert bookkeeping label. No CLI is invoked.
        training = example(task, *slot, COMMON)
        panel.attach(training, access=b"local", panel=b"fixtures", order=b"fixed", view_order=VIEWS)
        kind = BOUNDARIES[task].kind
        projected = training.project()
        row = {"kind": kind, "views": {}}
        for arm in VIEWS:
            view = projected[arm]
            kwargs = {"program": CALLBACK, "dependencies": DEPS, "visible": view}
            panel.freeze(slot, arm, **kwargs)
            body = panel.bundle(slot, arm, **kwargs)
            compile(body, "submission.py", "exec")
            files = {k: sha(v) for k, v in view.entries}
            values = []
            if run:
                for i, inputs in enumerate(INPUTS):
                    with worker(body) as send:
                        result = send(inputs)
                    require(
                        result
                        == {
                            "files": files,
                            "read": arm in ("P", "H"),
                            "value": EXPECTED[kind][i] if arm in ("R", "H") else None,
                        },
                        "Unexpected synthetic material, load or estimate",
                    )
                    checked += 1
                    values.append(result["value"])
            row["views"][arm] = {"package": sha(body), "files": files, "estimates": values}
        rows[task] = row
    return {
        "scope": "synthetic_files_only",
        "workers": checked,
        "attachments_executed": run,
        "tasks": rows,
        "model_calls": 0,
        "test_evaluations": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Execute the offline Docker fixtures")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(probe(run=args.run), args.out)
