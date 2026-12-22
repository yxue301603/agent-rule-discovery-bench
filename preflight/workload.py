"""Scenario arithmetic for review. Produces no jobs, credentials or scheduled runs."""

import argparse
from collections import defaultdict
import csv
from pathlib import Path
from transfer_review.checks.common import require, publish
from transfer_review.plan import budgets, slots
from transfer_review.review import TASKS, CLIENTS, REPEATS

LABELS = {
    "macro": ("宏布局", "新增 HPWL 评价"),
    "bbob": ("COCO BBOB", "函数评价上限"),
    "alchemy": ("Symbolic Alchemy", "动作"),
    "pbo": ("IOH/PBO", "函数评价上限"),
    "hpob": ("HPO-B", "新增查询上限"),
    "boptest": ("BOPTEST", "有效推进日"),
    "nab": ("NAB", "在线数据点"),
    "aslib": ("ASlib SAT12-INDU", "题"),
    "movielens": ("MovieLens 100K", "评分对"),
    "m4": ("M4", "历史或预测点"),
}


def workload():
    groups = defaultdict(list)
    for row in budgets():
        groups[row["benchmark"]].append(row)
    repeat = len(CLIENTS) * len(REPEATS)

    def interval(vals):
        return [min(vals), max(vals)]

    results = {}
    for task in TASKS:
        lines = groups[task]
        info = {"label": LABELS[task][0], "unit": LABELS[task][1], "available_scopes": len(lines)}
        for p in ("fit", "dev", "test"):
            info[p + "_units"] = interval([r[p] for r in lines])
            raw = [r[p + "_operations"] for r in lines]
            if task in ("aslib", "movielens"):
                require(set(raw) == {None}, "No implicit query budget")
                raw = [r[p] for r in lines]
            info[p + "_one_pass"] = None if set(raw) == {None} else interval(raw)
        counts = info["test_one_pass"]
        info["test_one_condition_all_clients"] = [x * repeat for x in counts]
        info["test_two_conditions_all_clients"] = [x * repeat * 2 for x in counts]
        info["test_three_conditions_all_clients"] = [x * repeat * 3 for x in counts]
        if task == "hpob":
            bound = lines[0]["test_new_max_with_native_stop"]
            info["current_initialization_upper_bound"] = dict(
                one=bound, two_conditions_all_clients=2 * repeat * bound
            )
        if task == "boptest":
            info["terminal_checks_per_condition_repeat_client"] = lines[0]["test"]
        results[task] = info
    positions = len(slots(TASKS))
    all_outers = sum(len(v) for v in groups.values()) * repeat
    require(repeat == 9 and positions == 90 and all_outers == 207, "Candidate scope changed")
    return dict(
        mode="Hypothetical Test workload. Not a job or an API cost forecast.",
        one_scope_per_task=positions,
        all_native_outer_folds=all_outers,
        repeat_per_condition=repeat,
        formal_jobs=0,
        model_cost_estimate=None,
        training_passes=None,
        conditions_selected=None,
        tasks=results,
    )


def fmt(bounds):
    if bounds is None:
        return "元数据表"
    low, high = bounds
    return str(low) if low == high else f"{low}–{high}"


def write_csv(data, path):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "候选任务",
                "原生工作单位",
                "Fit 一遍",
                "Dev 一遍",
                "Test 一份程序",
                "Test 一个条件 × 三端各三次",
                "Test 两个条件 × 三端各三次",
                "Test 三个条件 × 三端各三次",
                "口径",
            ]
        )
        for task, t in data["tasks"].items():
            entries = [t["label"], t["unit"]]
            for k in (
                "fit_one_pass",
                "dev_one_pass",
                "test_one_pass",
                "test_one_condition_all_clients",
                "test_two_conditions_all_clients",
                "test_three_conditions_all_clients",
            ):
                entries.append(fmt(t[k]))
            note = {
                "aslib": "任一外折范围，未选折",
                "movielens": "任一外折，未选折",
                "macro": "每起点另有 50 个共享已评布局",
                "hpob": "示例名义上限。以现有初值早停时单份上限 39139",
                "boptest": "每份另有 21 个不推进时钟的终止请求",
                "m4": "各阶段相同 10 万条序列，按点计",
                "bbob": "含验证及重复点。100D 为项目上限",
                "pbo": "多实例面板，不是固定实例重复版",
                "nab": "含预热。阈值校准仅 Dev",
                "alchemy": "200 动作每局",
            }[task]
            writer.writerow(entries + [note])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--csv", type=Path)
    a = parser.parse_args()
    report = workload()
    if a.csv:
        write_csv(report, a.csv)
    publish(report, a.out)
