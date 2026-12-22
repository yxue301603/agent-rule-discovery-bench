"""Two host-only examples of reading evidence from existing non-Test traces.

No new scores. No counterfactual data are submitted to a benchmark.
"""

import argparse
import csv
import io
from pathlib import Path
from random import Random

from transfer_review.checks.common import REPO, digest, index, publish, require
from transfer_review.plan import read
from transfer_review.review import encode, sha
from protocols.bbob.run import files_hash
from .bridge import CONTRACTS


def action_stream(seed, parameters, count):
    # Independent of observations by construction. Only the seed and bounds enter.
    random = Random(seed)
    for _ in range(count):
        yield {p["name"]: random.uniform(p["low"], p["high"]) for p in parameters}


def placement(home):
    results = home / "bench-results"
    cache = home / "bench-cache/macro/upstream/bbo/experiments/assets/main"
    summary = read(results / "accept-macro/summary.json")
    source = CONTRACTS / "example_macro.py"
    require(
        digest(source) == summary["callback_match"]["inputs"]
        and all(set(out.values()) == {digest(source)} for out in summary["final"].values()),
        "Final program is not the fixed policy",
    )
    records = {r["case_id"]: r for r in read(results / "host/macro.json")["runs"]}
    original = {r["case_id"]: r for r in read(results / "chain-macro-v3/bridge/summary.json")["records"]}
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(
        [
            "范围",
            "原电路",
            "起点种子",
            "新增评价序号",
            "提交配置 SHA-256",
            "观测 HPWL",
            "初始最佳 HPWL",
            "截至本次最佳 HPWL",
            "本次刷新最佳",
            "按种子与参数边界可复现",
        ]
    )
    rows = []
    for item in index("macro"):
        if item["part"] == "test":
            continue
        key = item["case_id"]
        task, seed = key.rsplit("/", 1)
        base = task + "__s" + seed
        config = read(cache / (base + ".json"))
        n = int(item["native_or_project_limit"])
        require(
            config["visible_task_id"] == task
            and n == config["evaluation_budget"]["new_evaluations"] == 200,
            "Source mismatch",
        )
        losses = [x["objectives"]["hpwl"] for x in config["initial_history"]]
        initial = best = min(losses)
        require(len(losses) == 50 and initial == records[key]["initial_loss"], "Start differs")
        events = results / "accept-macro/reference" / base / "evaluations"
        changes = []
        for i, x in enumerate(action_stream(int(seed), config["parameter_definitions"], n), 1):
            query = read(events / f"request_{49 + i}.json")
            response = read(events / f"response_{49 + i}.json")
            require(
                query["trial_id"] == 49 + i and query["config"] == x and response["status"] == "success",
                "A proposal cannot be reconstructed without previous HPWL",
            )
            loss = response["objectives"]["hpwl"]
            losses.append(loss)
            update = loss < best
            if update:
                best = loss
                changes.append([i, loss])
            w.writerow(
                [
                    item["part"],
                    task,
                    seed,
                    i,
                    sha(encode(x)),
                    loss,
                    initial,
                    best,
                    "是" if update else "否",
                    "是",
                ]
            )
        require(
            len(losses) == 250
            and sha(encode(losses)) == original[key]["trajectory"]
            and best == records[key]["final_loss"],
            "Outcome history differs",
        )
        rows.append(
            dict(
                case=key,
                stage=item["part"],
                initial=initial,
                final=best,
                updates=changes,
                exact_proposals=n,
            )
        )
    require(len(rows) == 16, "All Fit and Dev starts")
    return dict(
        submission=digest(source),
        cases=rows,
        proposals=sum(r["exact_proposals"] for r in rows),
        improved=sum(r["final"] < r["initial"] for r in rows),
        by_phase={
            p: dict(
                starts=sum(r["stage"] == p for r in rows),
                improved=sum(r["stage"] == p and r["final"] < r["initial"] for r in rows),
            )
            for p in ("fit", "dev")
        },
    ), buf.getvalue().encode("utf-8-sig")


def simplex(steps):
    require(len(steps) == 5 and all(len(t["x"]) == 2 for t in steps), "Five observations in 2D")
    best, other, worst = sorted(steps[:3], key=lambda r: r["y"])
    center = [(a + b) / 2 for a, b in zip(best["x"], other["x"], strict=True)]
    reflected = [2 * c - w for c, w in zip(center, worst["x"], strict=True)]
    expanded = [3 * c - 2 * w for c, w in zip(center, worst["x"], strict=True)]
    require(steps[3]["x"] == reflected and steps[3]["y"] < best["y"], "No such reflection")
    require(steps[4]["x"] == expanded and steps[4]["y"] < steps[3]["y"], "No such expansion")
    return dict(worst_initial=worst["query"], reflection=reflected, expansion=expanded)


def bbob(home):
    root = home / "bench-results/coco-grid"
    require(
        read(root / "summary.json")["observer"] == files_hash(root / "exdata"),
        "Observation archive changed",
    )
    record = read(home / "bench-results/bbob-panel/mac/summary.json")["records"][0]
    require(record["case_id"] == "f01/d2/i1" and record["part"] == "fit", "First example must be Fit")
    # Use only the measured objective and coordinates. The observer also
    # contains private evaluator fields, which are not exposed in this example.
    path = root / "exdata/fit/data_f1/bbobexp_f1_DIM2.tdat"
    with path.open() as f:
        require(next(f).startswith("% f evaluations"), "Unexpected COCO trace")
        lines = [next(f).split() for _ in range(5)]
    require(
        [int(row[0]) for row in lines] == [1, 2, 3, 4, 5] and all(len(row) == 7 for row in lines),
        "Not a contiguous observation prefix",
    )
    steps = [dict(query=int(r[0]), x=list(map(float, r[5:])), y=float(r[3])) for r in lines]
    return dict(
        case=record["case_id"],
        stage=record["part"],
        observations=steps,
        observer_precision="Displayed decimal values in original .tdat",
        **simplex(steps),
    )


def review(home, area, *, verify=False):
    data, content = placement(home)
    report = dict(
        reference_only=True,
        official_model_result=False,
        extra_queries=0,
        macro=data,
        bbob=bbob(home),
        ledger=sha(content),
        training_or_note_effect_identified=False,
    )
    js = area / "summary.json"
    log = area / "宏布局参考轨迹.csv"
    if verify:
        require(read(js) == report and log.read_bytes() == content, "Stale example or ledger")
    else:
        area.mkdir(parents=True, exist_ok=False)
        with log.open("xb") as f:
            f.write(content)
        publish(report, js)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    result = review(a.home.resolve(), a.out.resolve(), verify=a.verify)
    print(result["macro"]["by_phase"], result["bbob"]["observations"])
