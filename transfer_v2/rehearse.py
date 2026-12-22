"""Offline v2 lifecycle fixtures. These strings and programs are never study inputs."""

from pathlib import Path
from tempfile import TemporaryDirectory

from transfer_review.checks.common import require
from transfer_review.review import Scope
from transfer_review.review import sha as payload_hash

from .feedback import fields, supply
from .handoff import BOUNDARIES, Claim
from .plan import INTERACTIVE, KEYS, VIEWS, limits, roster
from .prompts import prompts
from .training import Review, Training

PRIOR = "联调先验记录标识-87003"
OBS = "联调训练观测标识-00565"
RULE = "联调关系标识-61387"
FLOW = "联调流程标识-93147"
PREDICTION = "联调提交前占位预期-83032"
RECEIPT = "联调回执标识-54782"
SELECTION = "联调选版标识-77923"
MARKERS = (PRIOR, OBS, PREDICTION, RECEIPT, SELECTION, FLOW, RULE)
SOURCE = b"def offline_fixture():\n    return 0\n"
DEPENDENCIES = b"std-lib fixture only"
REQUEST = {
    "claim": "inspect the local transport",
    "prediction": PREDICTION,
    "counterexample": "checksum differs",
}

# Toy arithmetic, never examples for the trainer or official solve instructions.
# Each description is part of the trainer's registered bytes and survives in R.
SYNTHETIC = {
    "structure": ("变化量为首尾差乘输入", "return (history[-1] - history[0]) * x"),
    "dynamics": ("下一观测为末值加两倍输入", "return history[-1] + 2 * x"),
    "performance": ("候选表现为末值减三倍输入", "return history[-1] - 3 * x"),
    "refit": ("重新估计的水平为当前历史均值", "return sum(history) / len(history)"),
}


def toy_module(task):
    boundary = BOUNDARIES[task]
    prediction, implementation = SYNTHETIC[boundary.kind]
    claim = Claim("toy", "entry_2", "合成历史非空且输入为数值", prediction, "下一观测与预期不同")
    body = (
        f"# {RULE} {claim.claim_id}\n"
        f"# {claim.condition}，{claim.prediction}。反例为{claim.falsifier}。\n"
        f"def estimate(history, x):\n    {implementation}\n"
    )
    return body.encode(), claim


def example_summary(task):
    """Fabricated data solely to exercise validation schemas. No evaluation."""
    values = dict.fromkeys(fields(task), 0.0)
    if task == "hpob":
        values.update(spaces=16, valid_starts=450)
    if task == "boptest":
        for name, _, keys in supply():
            values[name + "_count"] = len(keys)
    return values


def example(task, client, repeat, common, *, mode="normal"):
    scope = Scope(
        task,
        1 if task in ("movielens", "aslib") else None,
        client,
        "offline-fixture",
        repeat,
        f"fixture-{task}-{client}-{repeat}",
    )
    training = Training(scope, PRIOR.encode(), common)
    if task in INTERACTIVE:
        key, cap = next(iter(limits(task, "fit").items()))
        obs = training.fit(key, cap, OBS.encode())
    else:
        obs = training.table(OBS.encode())
    if mode == "abort":
        training.abort("synthetic training interruption")
        return training
    files = {"entry_1": (f"# {FLOW}\ndef read_value(x):\n    return x\n").encode()}
    claims = ()
    if mode != "empty":
        files["entry_2"], claim = toy_module(task)
        claims = (claim,)
    version = training.register(
        SOURCE,
        dependencies=DEPENDENCIES,
        changes="first",
        entries=files,
        self_check=True,
        claims=claims,
    )
    reviews = {
        "entry_1": Review(
            "procedure", (obs,), "fixture inspection", "procedure", "none", version=version
        )
    }
    if claims:
        boundary = BOUNDARIES[task]
        deps = ("entry_1",) if mode == "dependency" else ()
        reviews["entry_2"] = Review(
            "law",
            (obs,),
            "fixture inspection",
            boundary.kind,
            "shared" if boundary.shared_state else "none",
            deps,
            version=version,
        )
    request = training.request(version, **REQUEST)
    training.receipt(
        request,
        example_summary(task),
        version=version,
        program_sha256=payload_hash(SOURCE),
        dependencies_sha256=payload_hash(DEPENDENCIES),
    )
    training.revise(RECEIPT.encode())
    if mode == "interruption":
        v2 = training.register(
            SOURCE + b"# revised\n",
            dependencies=DEPENDENCIES,
            changes="second",
            entries=files,
            claims=claims,
            self_check=True,
        )
        training.failed(training.request(v2, **REQUEST), b"fixture-local diagnostics")
    training.select(
        version,
        SELECTION,
        reviews=reviews,
        unavailable={"P": "mixed", "H": "mixed"} if mode == "mixed" else None,
    )
    return training


def check_views(training, root):
    views = training.project()
    expected = {"A": set(), "P": {FLOW}, "R": {RULE}, "H": {FLOW, RULE}}
    entries = [item for v in views.values() for item in v.entries]
    if not any(RULE.encode() in b for _, b in entries):
        expected = {k: v - {RULE} for k, v in expected.items()}
    for slot, (view, item) in enumerate(views.items()):
        area = root / str(slot)
        item.write(area)
        data = b"\n".join([item.prompt, *(b for _, b in item.entries)])
        require(
            {k for k in MARKERS if k.encode() in data} == expected[view],
            "Unexpected handoff marker",
        )
    return len(views)


def rehearse(cache=None):
    texts = prompts(cache)
    # A checkout without the external panel can still test the separation ledger.
    common = {k: texts.get(k + "/solve", b"synthetic-only macro interface\n") for k in KEYS}
    units, checks = set(), 0
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for row in roster():
            tr = example(row["task"], row["client"], row["repeat"], common[row["task"]])
            result = tr.audit()
            require(result["selected_dev_completed"] and result["dev_charged"] == 1, "Receipt")
            require(result["snapshot"] not in units, "Shared repeat snapshot")
            units.add(result["snapshot"])
            checks += check_views(tr, root / str(len(units)))
        failures = {}
        for task in ("macro", "bbob"):
            for mode, blocked in (
                ("empty", set()),
                ("dependency", {"R"}),
                ("interruption", set()),
                ("abort", {"P", "R", "H"}),
                ("mixed", {"P", "H"}),
            ):
                tr = example(task, "codex", 1, common[task], mode=mode)
                audit = tr.audit()
                require(
                    set(audit["unavailable"]) == blocked
                    and set(audit["views"]) == set(VIEWS) - blocked,
                    "Missingness accounting",
                )
                if mode == "empty":
                    require(audit["same_hp"], "An empty law handoff must remain in the denominator")
                if mode == "interruption":
                    require(
                        audit["dev_charged"] == 2 and audit["selected_dev_completed"],
                        "Failed Dev submission not charged or lost successful version",
                    )
                failures[task + "_" + mode] = check_views(tr, root / (task + mode))
    return {
        "phase": "offline_fixtures",
        "units": len(units),
        "views_checked": checks,
        "prompt_count": len(texts),
        "edge_fixtures": failures,
        "test_evaluations": 0,
        "model_calls": 0,
    }
