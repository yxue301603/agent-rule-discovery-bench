"""Generate *review* material and exercise the host's handoff with fixed inputs.
No secret, launch, provider call, live Test or experiment assignment in this module.
"""

import argparse
from collections import defaultdict
from pathlib import Path
from statistics import fmean
from transfer_review.review import (
    TASKS,
    CLIENTS,
    Scope,
    TrainingLog,
    Material,
    Readiness,
    compare,
    encode,
    packet,
    sha,
)
from transfer_review.checks.common import require, publish, digest
from transfer_review.prompts import render, FIELDS
from transfer_review.plan import read, slots, budgets

HERE = Path(__file__).resolve().parent
CARDS = HERE / "cards.zh.json"
NOTE = "仅为离线交接样例。训练时检查过程序能否在另一批输入上运行，尚未验证任何规律。"
PROCEDURE = "流程占位，请先核对输入形状。"
FAKE_LAW = "关系占位，不代表从数据中发现了规律。"


def draft(task):
    body = read(CARDS)
    require(body.keys() == set(TASKS) and task in TASKS, "Original ten tasks required")
    c = body[task]
    fields = {
        **c,
        "task": c["task"] + "\n" + c["interface"] + "\n" + c["limits"],
        "access": "只使用当前授予的输入与接口。不同评测单元按原任务重置，不得访问宿主、其他会话或外网。",
        "training_limits": "这是核对稿。训练资源上限、验证次数及选版约定须经确认后填入。",
        "dev_contract": c["dev"] + " 这是待核准的验证反馈方案。",
        "artifact_contract": "评审时分开登记可检验的关系、操作流程和必须依赖的文件。允许交付的类型与范围待确认。",
        "logging": "将关键选择、触发条件与实际调用留给评测端复核。无法判断时如实说明，不要求披露私密思考。",
    }
    docs = {}
    for stage, keys in FIELDS.items():
        selected = {k: fields[k] for k in keys}
        if stage == "solve":
            selected["task"] = c["task"]
        docs[stage] = render(stage, selected)
    return docs


def paired_scores(results, bridge_run=None):
    # The registered seed-level score is calculated by the original scoring function.
    native = read(results / "host/macro.json")
    bridge = read((bridge_run or results / "bridge-macro-offline") / "summary.json")
    old = {r["case_id"]: r for r in native["runs"]}
    by_part = defaultdict(lambda: defaultdict(dict))
    for r in bridge["records"]:
        name, seed = r["case_id"].split("/")
        v = old[r["case_id"]]
        require(
            v["part"] == r["part"]
            and r["part"] in ("fit", "dev")
            and r["composite"] == v["composite_score"]
            and v["new"] == r["calls"] == 200
            and r["initial"] == v["initial"] == 50,
            "Incorrect macro record",
        )
        dest = by_part[r["part"]][name]
        require(seed not in dest, "Duplicate")
        dest[seed] = r["composite"]
    require(
        len(old) == len(bridge["records"]) == 16
        and all(len(by_part[k]) == n for k, n in {"fit": 5, "dev": 3}.items())
        and all(set(seeds) == {"2", "3"} for side in by_part.values() for seeds in side.values()),
        "Wrong macro coverage",
    )
    return {part: fmean(fmean(v.values()) for v in sets.values()) for part, sets in by_part.items()}


def text_packet(scope, common, snapshot, host, *, reviewed_text):
    """Text-only historical branch. Review the actual bytes, not extensions.
    Content classification is a human decision; decoding is no semantic review.
    """
    msg, entries = packet(scope=scope, common=common, view="H", snapshot=snapshot, host=host)
    require(
        len(entries) == 1 and reviewed_text == sha(entries[0][1]), "Only one reviewed text note is eligible"
    )
    text = entries[0][1].decode("utf-8", errors="strict")
    require(text.strip() and "\0" not in text, "Plain text required")
    return msg, text


def rehearse(client, scores):
    prompts = draft("macro")
    common = prompts["solve"]
    scope = Scope("macro", None, client, "offline-transport-only", 1, "historical-text-fixture")
    state = TrainingLog(scope, b"No law asserted", reviewed_fields=frozenset(["composite"]))
    fit = state.fit(stage="fit", evidence=encode({"composite": scores["fit"], "type": "reference"}))
    policy = b"fixed-reference-only"
    candidate = state.register(candidate=policy, entries={})
    req = state.request_dev(version=candidate, prediction=b"Check native execution, no law claimed")
    feedback, fields = state.receive(request_id=req, stage="dev", native={"composite": scores["dev"]})
    state.revision(b"Record receipt; result is a transport test")
    note = NOTE.encode()
    selected = state.register(candidate=policy, entries={"entry_1": note})
    material = Material(
        "entry_1",
        "procedure",
        (),
        (fit, feedback),
        scope.identity(),
        selected,
        sha(note),
        "Fixed public fixture text",
        True,
        note,
    )
    snap = state.freeze(
        version=selected, selection_record=b"Explicit fixture selection", materials=(material,)
    )
    a, _ = packet(scope=scope, common=common, view="A")
    c, carried = text_packet(scope, common, snap, state, reviewed_text=sha(NOTE.encode()))
    require(a == c and carried == NOTE and note not in a, "Treatment mismatch")
    return dict(
        common_digest=sha(a),
        note_digest=sha(note),
        scope=scope.identity(),
        frozen=snap.fingerprint(),
        phases=[e.phase for e in state.records] + ["freeze"],
        identical_core=True,
        only_text=True,
        dev_feedback=fields,
        view="A/C rehearsal only",
        discovery_verified=False,
        usage_verified=False,
    )


def project_views(client):
    """Exercise the separate meeting proposals with unmistakable dummy material."""
    scope = Scope("macro", None, client, "offline-transport-only", 1, "separate-meeting-fixture")
    common = draft("macro")["solve"]
    host = TrainingLog(scope, b"unknown", reviewed_fields=frozenset())
    fit = host.fit(stage="fit", evidence=b"fixture only")
    entries = {"entry_1": FAKE_LAW.encode(), "entry_2": PROCEDURE.encode()}
    v = host.register(candidate=b"reference", entries=entries)
    materials = tuple(
        Material(
            k, role, (), (fit,), scope.identity(), v, sha(entries[k]), "Fixture only", True, entries[k]
        )
        for k, role in zip(entries, ("law", "procedure"), strict=True)
    )
    snap = host.freeze(version=v, selection_record=b"illustration", materials=materials)
    c = compare(scope=scope, common=common, left="H", right="P", snapshot=snap, host=host)
    assert not c["identical_access"] and c["entry_counts"] == [2, 1]
    ready = Readiness(
        scope=scope,
        common=common,
        access=b"fixture",
        budget=b"example only",
        views=("A", "H", "R", "P"),
        snapshot=snap,
        host=host,
    )
    subsets = {}
    for view in ("A", "H", "R", "P"):
        data = {} if view == "A" else {"snapshot": snap, "host": host}
        msg, items = packet(scope=scope, common=common, view=view, **data)
        require(msg == common, "Different prompt")
        subsets[view] = [k for k, v in items]
        ready.record(view, policy=b"same response fixture")
    require(
        subsets == {"A": [], "H": ["entry_1", "entry_2"], "R": ["entry_1"], "P": ["entry_2"]},
        "Wrong projection",
    )
    return dict(receipt=ready.receipt(), subsets=subsets, not_assigned=True, comparison=c)


def emit(results, out):
    out.mkdir(parents=True, exist_ok=False)
    for task in TASKS:
        for stage, content in draft(task).items():
            dest = out / "prompts" / task / (stage + ".txt")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
    slots_all = slots(TASKS)
    require(
        len(slots_all) == 90 and all(r["model_id"] is None and r["conditions"] is None for r in slots_all),
        "Should have no assignment",
    )
    publish(slots_all, out / "unassigned.json")
    publish(budgets(), out / "native-budgets.json")
    scores = paired_scores(results)
    transcript = {k: rehearse(k, scores) for k in CLIENTS}
    projected = {k: project_views(k) for k in CLIENTS}
    public = draft("macro")
    fixture = dict(
        common=public["solve"].decode(),
        fit=public["fit"].decode(),
        dev=public["dev"].decode(),
        feedback={"composite": scores["dev"]},
        note=NOTE,
    )
    # Only this file may be mounted into the local CLI simulator.
    publish(fixture, out / "transport.json")
    publish(
        dict(
            mode="technical rehearsal",
            model_calls=0,
            test_runs=0,
            launch_enabled=False,
            slots=len(slots_all),
            prompts=50,
            cards=digest(CARDS),
            reference_scores=scores,
            text_fixture=transcript,
            meeting_fixture=projected,
            transport=digest(out / "transport.json"),
        ),
        out / "summary.json",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    emit(a.results, a.out)
