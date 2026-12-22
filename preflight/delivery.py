"""Local CLI -> checked reference program -> native Fit/Dev -> local CLI.
The two selected workloads are integration checks, never live model runs.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
from transfer_review.checks.common import digest, publish, require, rows, REPO
from transfer_review.review import CLIENTS, sha
from transfer_review.plan import read
from .flow import NOTE, draft, paired_scores

ROOT = Path(__file__).resolve().parent
PROBE = ROOT / "probe_policy.py"
NODE = "node:24.24.0-bookworm-slim"


def offline(cache, task, area, phase, feedback, registered=None):
    target = area / (phase + "-fixture.json")
    prompts = draft(task)
    source = PROBE.read_text()
    fixture = dict(
        phase=phase,
        common=prompts["solve"].decode(),
        fit=prompts["fit"].decode(),
        prior=prompts["prior"].decode(),
        priorOutput="事前记录样例。使用固定程序，尚不声称发现了关系。",
        prediction="提交前预计程序会复现参考轨迹与计数。此项仅供流程联调。",
        registered=registered,
        dev=prompts["dev"].decode(),
        feedback=feedback,
        probe=source,
        note=NOTE,
    )
    publish(fixture, target)
    cmd = [
        "docker",
        "run",
        "--platform=linux/arm64",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--cap-drop",
        "ALL",
        "--read-only",
        "--user",
        "node",
        "--tmpfs",
        "/tmp:exec,mode=1777",
        "-v",
        str(cache / "clients-linux") + ":/clients:ro",
        "-v",
        str(ROOT / "clients.mjs") + ":/check.mjs:ro",
        "-v",
        str(target) + ":/fixture.json:ro",
        "-w",
        "/tmp",
        NODE,
        "node",
        "/check.mjs",
        "--fixture",
    ]
    got = subprocess.run(cmd, check=True, capture_output=True)
    reply = json.loads(got.stdout)
    require(
        reply["offline"] and reply["billed_requests"] == 0 and reply["synthetic_usage_only"],
        "Nonfixture response",
    )
    require(
        reply["common"] == sha(prompts["solve"]) and reply["note"] == sha(NOTE.encode()),
        "Incorrect prompt or note",
    )
    require(set(reply["clients"]) == set(CLIENTS), "Missing client")
    publish(reply, area / (phase + "-response.json"))
    expected = ["prior", "fit"] if phase == "submit" else ["dev-revision", "fresh", "with-note"]
    programs = set()
    claims = set()
    priors = set()
    for _name, client in reply["clients"].items():
        require(client["ok"] and [q["stage"] for q in client["rounds"]] == expected, "Offline CLI failure")
        for q in client["rounds"]:
            req = q["requests"][0]
            require(
                len(q["requests"]) == 1 and req["tools"] == [] and q["ok"] and req["delivered"], "Delivery"
            )
            require(req["stageInWorkspace"] is False, "Workspace disclosed the stage")
            rev = q["stage"] == "dev-revision"
            require(
                req["validationScore"] == rev and req["note"] == (q["stage"] == "with-note"),
                "Cross-stage leak",
            )
            require(q["outputSha256"] == sha(q["output"].encode()), "Response digest")
            require(
                req["priorOutput"] == (q["stage"] in ("fit", "dev-revision"))
                and req["submittedCode"] == req["prediction"] == rev,
                "Revision input boundary",
            )
            if q["stage"] == "prior":
                priors.add(q["output"])
            elif q["stage"] == "fit":
                payload = json.loads(q["output"])
                programs.add((payload["program"] + "\n").encode())
                claims.add(payload["prediction"])
            elif rev:
                require(q["output"] == NOTE, "Summary changed")
            else:
                programs.add((q["output"] + "\n").encode())
    require(programs == {PROBE.read_bytes()}, "Reference program changed")
    if phase == "submit":
        require(
            priors == {fixture["priorOutput"]} and claims == {fixture["prediction"]},
            "Unexpected prior or claim",
        )
        return dict(
            priorOutput=next(iter(priors)),
            program=next(iter(programs)).decode(),
            prediction=next(iter(claims)),
        )
    return next(iter(programs))


def validate(task, results, bridge):
    observed = read(bridge / "summary.json")
    require(
        observed["task"] == task and observed["model_calls"] == observed["fresh_test_calls"] == 0,
        "Wrong phase",
    )
    require(observed["probe"] == digest(PROBE), "Probe changed")
    records = observed["records"]
    require(all(r["part"] in ("fit", "dev") for r in records), "Test record in rehearsal")
    if task == "macro":
        values = paired_scores(results, bridge)
        feedback = {"composite": values["dev"]}
        before = read(results / "bridge-macro-offline/summary.json")
    else:
        ref = {r["case_id"]: r for r in rows(results / "coco-grid/cases.csv")}
        require(len(records) == len({r["case_id"] for r in records}) == 80, "Integration panel size")
        for r in records:
            direct = ref[r["case_id"]]
            require(
                direct["part"] == r["part"]
                and r["calls"] == int(direct["calls"])
                and r["first_hit"] == (int(direct["first_hit"]) if direct["first_hit"] else None),
                "Native hit or counter differs",
            )
        dev = [r for r in records if r["part"] == "dev"]
        feedback = {"sample_cases": len(dev), "sample_hits": sum(r["first_hit"] is not None for r in dev)}
        before = read(results / "bridge-bbob-offline/summary.json")
    require(before["records"] == records, "Replay trajectory differs")
    return feedback, dict(
        cases=len(records),
        queries=sum(r["calls"] for r in records),
        direct_reference_matches=True,
        actions_and_values_match_prior_probe=True,
    )


def run(task, home, area):
    cache = home / "bench-cache"
    results = home / "bench-results"
    area.mkdir(parents=True, exist_ok=False)
    # A comparator for the rehearsal only. The three identical receipts are
    # de-duplicated here. No formal run uses this shortcut.
    record = offline(cache, task, area, "submit", {"pending": True})
    publish(record, area / "before-feedback.json")
    content = record["program"].encode()
    received = area / "received.py"
    received.write_bytes(content)
    bridge = area / "bridge"
    command = [
        str(home / "bench-env" / task / "bin/python"),
        "-B",
        "-m",
        "preflight.bridge",
        task,
        "--cache",
        str(cache),
        "--out",
        str(bridge),
        "--received-probe",
        str(received),
    ]
    env = {
        **os.environ,
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(cache / "mpl"),
        "XDG_CACHE_HOME": str(cache / "xdg"),
    }
    subprocess.run(command, cwd=REPO, env=env, check=True)
    feedback, panel = validate(task, results, bridge)
    require(read(area / "before-feedback.json") == record, "Registration changed")
    final = offline(cache, task, area, "receipt", feedback, record)
    require(final == content, "Different final mock response")
    publish(
        dict(
            task=task,
            launch_enabled=False,
            actual_model_calls=0,
            test_evaluations=0,
            simulated_requests=15,
            identical_fixture_code=True,
            reference_program=digest(received),
            registration=digest(area / "before-feedback.json"),
            revision_received_program_and_prediction=True,
            task_card=sha(draft(task)["solve"]),
            sample=panel,
            feedback_fixture=feedback,
            scope="Three local CLI binaries with synthetic responses. One replay per identical program for wiring only.",
        ),
        area / "summary.json",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=["macro", "bbob"])
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    try:
        run(a.task, a.home.resolve(), a.out.resolve())
    except subprocess.CalledProcessError as exc:
        if exc.stderr:
            print(exc.stderr.decode(errors="replace")[-700:])
        raise
