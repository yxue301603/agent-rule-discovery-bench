"""Render a private, offline comparison worksheet. No submission or launch code."""

import argparse
import json
from pathlib import Path

from transfer_review.checks.common import REPO, require
from transfer_review.plan import budgets
from .workload import workload

DOCUMENT = "首轮方案对照.html"


def options():
    base = workload()
    plans = {}
    all_rows = budgets()
    multiple = 2 * base["repeat_per_condition"]
    hpob = base["tasks"]["hpob"]["current_initialization_upper_bound"]["two_conditions_all_clients"]
    end = multiple * base["tasks"]["boptest"]["terminal_checks_per_condition_repeat_client"]
    for name in ("two", "ten", "all"):
        lines = []
        for task, item in base["tasks"].items():
            if name == "two" and task not in ("macro", "bbob"):
                continue
            scopes = [r for r in all_rows if r["benchmark"] == task]
            combined = sum(
                r["test"] if r["test_operations"] is None else r["test_operations"] for r in scopes
            )
            expansion = len(scopes) if name == "all" else 1
            counts = [multiple * combined] * 2 if name == "all" else item["test_two_conditions_all_clients"]
            note = {
                "macro": "每起点另有 50 个已评价布局",
                "bbob": "每实例上限 100D，含重复点与验证",
                "hpob": f"原示例名义上限。按当前初值和早停至多 {hpob:,} 次",
                "boptest": f"另有 {end:,} 次空终止请求",
                "pbo": "原版多实例面板，不同版本的固定目标仍需核准",
                "nab": "包含原预热期",
                "m4": "按预测点计，十万条序列重复预测",
                "alchemy": "每局 200 步",
                "aslib": "各外折重训并保留原截止" if name == "all" else "单折范围，未选折",
                "movielens": "各外折独立训练" if name == "all" else "未选折",
            }[task]
            unit = item["unit"] if task != "m4" else "预测点"
            lines.append(
                dict(task=item["label"], units=unit, work=counts, note=note, programs=multiple * expansion)
            )
        total = sum(x["programs"] for x in lines)
        require(total == dict(two=36, ten=180, all=414)[name], "Changed planning scope")
        plans[name] = dict(pairs=total // 2, programs=total, items=lines)
    return plans


def render(home):
    source = Path(__file__).with_name("choices.template").read_text()
    data = json.dumps(options(), ensure_ascii=False, separators=(",", ":"))
    require("<" not in data and source.count("{{COUNTS}}") == 1, "Incorrect worksheet")
    (home / DOCUMENT).write_text(source.replace("{{COUNTS}}", data), encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    a = p.parse_args()
    render(a.home.resolve())
