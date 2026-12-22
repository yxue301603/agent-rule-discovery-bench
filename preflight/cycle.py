"""Exercise Fit -> preregistration -> Dev -> revision -> freeze -> two clean CLI inputs.

Use only the already computed, source-checked reference evidence. The server is
synthetic, the histories are separate per client and no solver is rerun here.
No access decision, new evaluation or training limit is made by this example.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess

from transfer_review.checks.common import REPO, require, digest, rows, publish, index
from transfer_review.plan import read
from transfer_review.review import CLIENTS, Material, Scope, TrainingLog, encode, packet, sha
from . import bbob_feedback
from .audit import check_calls
from .delivery import PROBE, NODE
from .flow import draft, NOTE, paired_scores, text_packet

CLIENT_SCRIPT = Path(__file__).with_name("clients.mjs")
STAGES = ("prior", "explore", "submit", "revise", "freeze", "fresh", "with-note")
PRIOR = "先验记录样例。只检查已知参考方法的接口，尚无发现主张。"
OBS = "本地流程样例中的 Fit 观测"
PRED = "提交前预期样例。独立核对同一已登记程序的原始计数和回执可否重现。"
VAL = "本地流程样例中的 Dev 回执"
DECISION = "反馈后的判断样例。保留参考程序，回执未验证新规律。"
MARKS = (PRIOR, OBS, PRED, VAL, DECISION, NOTE)
EXPECTED = {
    "prior": (),
    "explore": (0,),
    "submit": (0, 1),
    "revise": (0, 1, 2, 3),
    "freeze": (0, 1, 2, 3, 4),
    "fresh": (),
    "with-note": (5,),
}


def turn(area, cache, stage, msg, answer):
    """A single offline exchange on three real binaries. Only visible text goes in."""
    src = area / (stage + "-request.json")
    target = area / (stage + "-response.json")
    expected = [k in EXPECTED[stage] for k in range(len(MARKS))]
    require([marker in msg for marker in MARKS] == expected, "Cross-stage markers before dispatch")
    contents = dict(prompt=msg, answer=answer, markers=MARKS)
    # A saved pair can be replayed in a *new verification*, without overwriting the original.
    if target.exists():
        require(read(src) == json.loads(encode(contents)), "Archived input changed")
        doc = read(target)
    else:
        require(not (area / "summary.json").exists(), "Incomplete archive")
        publish(contents, src)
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
            str(CLIENT_SCRIPT.resolve()) + ":/check.mjs:ro",
            "-v",
            str(src) + ":/fixture.json:ro",
            "-w",
            "/tmp",
            NODE,
            "node",
            "/check.mjs",
            "--exchange",
        ]
        proc = subprocess.run(cmd, check=True, capture_output=True)
        doc = json.loads(proc.stdout)
        publish(doc, target)
    require(
        doc["offline"]
        and doc["billed_requests"] == 0
        and doc["synthetic_usage_only"]
        and set(doc["clients"]) == set(CLIENTS),
        "CLI provenance",
    )
    outputs = {}
    for name, client in doc["clients"].items():
        require(client["ok"] and len(client["rounds"]) == 1, "Single turn required")
        r = client["rounds"][0]
        require(
            r["ok"]
            and r["code"] == 0
            and len(r["requests"]) == 1
            and r["promptSha256"] == sha(("offline-transport-fixture-50398\n" + msg).encode()),
            "Prompt digest",
        )
        req = r["requests"][0]
        require(
            req["delivered"]
            and req["evidence"] == expected
            and not req["tools"]
            and not req["stageInWorkspace"],
            "Unexpected HTTP payload",
        )
        require(r["output"] == answer and r["outputSha256"] == sha(answer.encode()), "Reply drift")
        outputs[name] = r["output"]
    return outputs


def fit_observations(task, results):
    if task == "macro":
        # The original public observations include objectives for all 50+200 trials.
        # Use only the initial and final best objective here, never score anchors.
        valid = {r["case_id"] for r in index(task) if r["part"] == "fit"}
        native = read(results / "host/macro.json")["runs"]
        selected = [r for r in native if r["part"] == "fit"]
        require(
            len(valid) == len(selected) == 10 and {r["case_id"] for r in selected} == valid,
            "Wrong macro Fit split",
        )
        return dict(observed_best_hpwl=sorted([[r["initial_loss"], r["final_loss"]] for r in selected]))
    require(task == "bbob", "Unknown task")
    sample = list(rows(results / "coco-grid/cases.csv"))
    check_calls(sample, index(task))
    groups = defaultdict(list)
    for row in sample:
        if row["part"] == "fit":
            groups[int(row["limit"]) // 100].append(row)
    require(
        set(groups) == set(bbob_feedback.DIMS) and all(len(x) == 144 for x in groups.values()),
        "Fit coverage",
    )
    return dict(
        by_dimension=[
            dict(
                dimension=d,
                runs=len(values),
                calls=sum(int(v["calls"]) for v in values),
                final_hits=sum(bool(v["first_hit"]) for v in values),
            )
            for d, values in sorted(groups.items())
        ]
    )


def dev_receipt(task, results):
    if task == "macro":
        data = dict(composite=paired_scores(results)["dev"])
        return data, data, 6
    require(task == "bbob", "Unknown task")
    proof = read(results / "bbob-dev-curves.json")
    info = proof["native_CDFs"]
    data = bbob_feedback.unpack(info)
    require(
        sha(encode(data)) == proof["field_digest"]
        and proof["contributions"] == 576
        and all(c["runs"] == 96 for c in info),
        "Invalid curve evidence",
    )
    return data, dict(cumulative_hits_by_query=info), 576


def same(values):
    require(len(set(values.values())) == 1, "Different mock responses must not share a replay")
    return next(iter(values.values()))


def execute(home, task, area, *, check_only=False, prepared=False, ac_reference=False):
    results = home / "bench-results"
    cache = home / "bench-cache"
    if check_only:
        require(
            (area / "summary.json").is_file()
            and all((area / (s + "-response.json")).is_file() for s in STAGES),
            "No complete transcript. Not rerunning.",
        )
    else:
        area.mkdir(parents=True, exist_ok=False)
    fixture = PROBE
    if ac_reference:
        from .acceptance import materials, callbacks, CONTRACTS, PRIORITY

        require(prepared and task in PRIORITY, "A/C rehearsal on two reviewed examples only")
        base = results / "ac-draft"
        materials(home, base, verify=True)
        source = {k: (base / task / (k + ".txt")).read_bytes() for k in draft(task)}
        fixture = CONTRACTS / f"example_{task}.py"
    elif prepared:
        from .projections import texts, audit_common

        expected = texts(task, audit_common(cache) if task == "macro" else "")
        base = results / "materials/prompts" / task
        source = {k: (base / (k + ".txt")).read_bytes() for k in expected}
        require(source == expected, "Prepared prompt does not match its source")
    else:
        source = draft(task)
    docs = {k: v.decode() for k, v in source.items()}
    code = fixture.read_text().strip()
    stages = []

    def exchange(stage, parts, reply):
        require(stage == STAGES[len(stages)], "Wrong training order")
        outputs = turn(area, cache, stage, "\n".join(parts), reply)
        stages.append(stage)
        return outputs

    priors = exchange("prior", [docs["prior"]], PRIOR)
    fields = frozenset(["composite"] if task == "macro" else bbob_feedback.fields())
    scopes = {k: Scope(task, None, k, "offline-fixture", 1, "retrospective-cycle") for k in CLIENTS}
    logs = {k: TrainingLog(scopes[k], v.encode(), reviewed_fields=fields) for k, v in priors.items()}
    history = [docs["fit"], same(priors)]
    initial = exchange("explore", history, code)
    require(same(initial) == code, "Unknown probe")
    # Only Fit observations are inserted before selection and prediction.
    fit = fit_observations(task, results)
    support = {k: log.fit(stage="fit", evidence=encode(fit)) for k, log in logs.items()}
    history = history + [same(initial), OBS, encode(fit).decode(), docs["dev"]]
    candidates = exchange("submit", history, encode(dict(program=code, prediction=PRED)).decode())
    pending = {}
    receipt = {}
    for k, log in logs.items():
        submitted = json.loads(candidates[k])
        require(submitted["program"] == code, "New code cannot use the fixed receipts")
        version = log.register(candidate=(submitted["program"] + "\n").encode(), entries={})
        pending[k] = log.request_dev(version=version, prediction=submitted["prediction"].encode())
        receipt[k] = dict(
            version=version,
            request=pending[k],
            prediction=submitted["prediction"],
            program=digest(fixture),
            fit_observations=sha(encode(fit)),
        )
    path = area / "before-dev.json"
    if check_only:
        require(read(path) == receipt, "Prediction or registration changed after receipt")
    else:
        publish(receipt, path)
    if ac_reference:
        registered = (json.loads(same(candidates))["program"] + "\n").encode()
        callback = callbacks(home, task, area, registered, check_only)
    # No Dev data enter the visible history until after the host registers each client.
    values, brief, n = dev_receipt(task, results)
    feedback = {}
    for k, log in logs.items():
        event, visible = log.receive(request_id=pending[k], stage="dev", native=values)
        require(
            visible
            == (brief if task == "macro" else bbob_feedback.unpack(brief["cumulative_hits_by_query"])),
            "Dev projection lost data",
        )
        feedback[k] = event
    history = history + [same(candidates), VAL, encode(brief).decode()]
    revised = exchange("revise", history, DECISION)
    for k, log in logs.items():
        log.revision(revised[k].encode())
    notes = exchange("freeze", history + [same(revised), docs["freeze"]], NOTE)
    common = {}
    carried = {}
    checks = {}
    for k, log in logs.items():
        note = notes[k].encode()
        final = log.register(candidate=(code + "\n").encode(), entries={"entry_1": note})
        item = Material(
            "entry_1",
            "procedure",
            (),
            (support[k], feedback[k]),
            scopes[k].identity(),
            final,
            sha(note),
            "Synthetic no-claim explanation",
            True,
            note,
        )
        snap = log.freeze(
            version=final, selection_record=b"Only public fixture requested", materials=(item,)
        )
        a, entries = packet(scope=scopes[k], common=docs["solve"].encode(), view="A")
        c, text = text_packet(scopes[k], a, snap, log, reviewed_text=sha(NOTE.encode()))
        require(a == c and not entries and text == NOTE, "Different shared prompt")
        common[k] = a.decode()
        carried[k] = text
        checks[k] = dict(
            scope=scopes[k].identity(),
            events=[r.phase for r in log.records],
            frozen=snap.fingerprint(),
            evidence=sha(encode(values)),
        )
    aout = exchange("fresh", [same(common)], code)
    cout = exchange("with-note", [same(common), same(carried)], code)
    require(aout == cout and len({v["scope"] for v in checks.values()}) == 3, "Incorrect offline program")
    report = dict(
        task=task,
        simulated_requests=len(CLIENTS) * len(stages),
        stages=stages,
        clients=checks,
        retrospective=True,
        actual_model_calls=0,
        new_test_evaluations=0,
        launch_enabled=False,
        claim="Fixed responses and existing Fit/Dev observations. No evidence of learning or use.",
        fit_observations=fit,
        dev_cases=n,
        dev_fields=len(values),
        same_common_input=True,
        note_only_in_treatment=True,
        registration=digest(path),
    )
    if prepared:
        report["material_prompts"] = {k: sha(v) for k, v in source.items()}
    if ac_reference:
        report["callback_match"] = callback
        report["final"] = {
            k: {"A": sha((aout[k] + "\n").encode()), "C": sha((cout[k] + "\n").encode())} for k in CLIENTS
        }
        require(
            all(row["A"] == row["C"] == callback["inputs"] for row in report["final"].values()),
            "Final program differs from fixture",
        )
    if check_only:
        require(read(area / "summary.json") == report, "Stale report")
    else:
        publish(report, area / "summary.json")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=("macro", "bbob"))
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--verify", action="store_true")
    p.add_argument("--prepared", action="store_true", help="Use the reviewed host-side prompt files")
    args = p.parse_args()
    try:
        execute(
            args.home.resolve(),
            args.task,
            args.out.resolve(),
            check_only=args.verify,
            prepared=args.prepared,
        )
    except subprocess.CalledProcessError as exc:
        if exc.stderr:
            print(exc.stderr.decode(errors="replace")[-700:])
        raise
