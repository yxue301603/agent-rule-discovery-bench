"""A/C review materials and fixed reference callback acceptance tests.

Local simulations only. No model, paid provider, formal condition or Test run.
A Dev receipt is replayed only after the registered example produces the same
complete Fit/Dev trajectories as the original scored reference on this host.
"""

import argparse
from pathlib import Path
from collections import Counter

from transfer_review.checks.common import REPO, digest, publish, require, index
from transfer_review.plan import read
from transfer_review.review import TASKS, encode, sha
from .bridge import CONTRACTS, macro, bbob, reviewed_program
from .projections import texts, audit_common

PRIORITY = ("macro", "bbob")


def freeze_instruction():
    old = (REPO / "transfer/prompts.md").read_text()
    instruction = old.split("## C 总结\n", 1)[1].split("\n## ", 1)[0].strip()
    require(
        instruction and "纯文字摘要" in instruction and "代码或模型参数" in instruction,
        "Missing original text-only instruction",
    )
    return (
        instruction + "\n只交这份文字。训练记录和版本选择原因另交评测方。"
        "不附具体参数、文件、原始样本或可执行片段。"
    ).encode()


def proposal(task, common):
    docs = texts(task, common)
    docs["freeze"] = freeze_instruction()
    if task in PRIORITY:
        api = (CONTRACTS / f"{task}.txt").read_text().strip().encode()
        for stage in ("prior", "fit", "solve"):
            docs[stage] += b"\n\n" + api
    return docs


def materials(home, area, *, verify=False):
    common = audit_common(home / "bench-cache")
    if not verify:
        area.mkdir(parents=True, exist_ok=False)
    expected = {}
    for task in TASKS:
        for stage, content in proposal(task, common).items():
            name = f"{task}/{stage}.txt"
            dest = area / name
            expected[name] = sha(content)
            if not verify:
                dest.parent.mkdir(exist_ok=True)
                with dest.open("xb") as fp:
                    fp.write(content)
            require(not dest.is_symlink() and dest.read_bytes() == content, "Different prompt " + name)
    report = dict(
        prompts=expected,
        source=digest(REPO / "transfer/prompts.md"),
        assigned=False,
        formal_launch=False,
        training_caps=None,
        models=None,
        conditions_confirmed_this_run=False,
        note="For discussion. Two tasks include concrete draft callbacks. No approved run plan.",
    )
    if verify:
        require(report == read(area / "manifest.json"), "A/C prompt manifest changed")
    else:
        publish(report, area / "manifest.json")
    names = {p.relative_to(area).as_posix() for p in area.rglob("*") if p.is_file()}
    require(names == set(expected) | {"manifest.json"}, "Unexpected contents in A/C proposal")
    return report


def callbacks(home, task, area, source, check_only):
    results = home / "bench-results"
    contract = CONTRACTS / f"example_{task}.py"
    require(task in PRIORITY and source == contract.read_bytes(), "Only the fixed example is supported")
    prefix = area / "reference"
    received = prefix / "received.py"
    casefile = prefix / "trajectory.jsonl"
    if not check_only:
        prefix.mkdir(exist_ok=False)
        with received.open("xb") as fp:
            fp.write(source)
    reviewed_program(task, received)
    registration = digest(area / "before-dev.json")
    reference = read(
        results
        / ("chain-macro-v3/bridge/summary.json" if task == "macro" else "bbob-panel/mac/summary.json")
    )["records"]
    roster = {r["case_id"]: r["part"] for r in index(task) if r["part"] != "test"}
    if not check_only:
        with casefile.open("xb") as output:
            count = 0

            def check_row(row):
                nonlocal count
                require(roster.get(row["case_id"]) == row["part"], "Wrong non-test roster")
                require(row == reference[count], "Different reference trajectory at " + row["case_id"])
                output.write(encode(row) + b"\n")
                output.flush()
                count += 1
                if count % 80 == 0:
                    print("Callback:", task, count, flush=True)

            if task == "macro":
                rows = macro(home / "bench-cache", prefix, received=received)
                for row in rows:
                    check_row(row)
            else:
                rows = bbob(
                    home / "bench-cache", prefix, entire=True, received=received, progress=check_row
                )
            require(rows == reference, "Incomplete reference")
    require(
        len(reference) == len(roster) and {r["case_id"]: r["part"] for r in reference} == roster,
        "Missing reference cases",
    )
    require(
        casefile.read_bytes() == b"".join(encode(row) + b"\n" for row in reference),
        "Cannot reuse stored feedback for a different program",
    )
    if task == "bbob":
        require(
            digest(prefix / "rng.json") == digest(results / "bbob-panel/mac/rng.json"), "New initial state"
        )
    memo = dict(
        task=task,
        inputs=digest(received),
        adapter=digest(CONTRACTS / "worker.py"),
        registration=registration,
        matching_records=len(reference),
        stages=dict(Counter(r["part"] for r in reference)),
        queries=sum(r["calls"] for r in reference),
        trace=digest(casefile),
        verified_before_feedback=True,
        model_calls=0,
        test_calls=0,
        receipt_source="Previous reference. Reuse allowed only after identical non-Test replay.",
    )
    if check_only:
        require(read(prefix / "summary.json") == memo, "Stale callback check")
    else:
        publish(memo, prefix / "summary.json")
    return memo


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("materials", *PRIORITY))
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    home = args.home.resolve()
    path = args.out.resolve()
    if args.operation == "materials":
        saved = materials(home, path, verify=args.verify)
        print(len(saved["prompts"]), "draft prompt files")
    else:
        from .cycle import execute

        result = execute(
            home, args.operation, path, check_only=args.verify, prepared=True, ac_reference=True
        )
        print(result["callback_match"])


if __name__ == "__main__":
    main()
