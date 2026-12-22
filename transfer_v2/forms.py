"""Regenerate the protocol sheets from the plan, leaving provider and spend fields blank."""

import csv
import json
from pathlib import Path

from transfer_review.checks.common import require

from .plan import roster


def write_tables(directory, plan):
    tables = json.loads(Path(__file__).with_name("templates.zh.json").read_bytes())
    directory.mkdir(parents=True, exist_ok=False)
    for title, labels in tables["headings"].items():
        with (directory / (title + ".csv")).open("x", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(labels)
            if title == "配对登记":
                for row in roster():
                    task, cli, r = row["task"], row["client"], row["repeat"]
                    meta = tables["tasks"][task]
                    cells = [
                        f"{task}-{cli}-{r}",
                        meta["title"],
                        meta["scope"],
                        tables["clients"][cli],
                        r,
                        "协议已定，未启动",
                    ]
                    writer.writerow(cells + [""] * (len(labels) - len(cells)))
            if title == "工作量":
                require(tables["tasks"].keys() == plan["workloads"].keys(), "Workload headings")
                for task, p in plan["workloads"].items():
                    meta = tables["tasks"][task]
                    total = p["dev_all_max"] + p["test_all"] + p["calibration_all"]
                    if task == "hpob":
                        total = f"{total} 次新增"
                    elif task == "m4":
                        total = f"{total} 个预测点"
                    else:
                        total += p["fit_all"]
                    writer.writerow(
                        [
                            meta["title"],
                            meta["unit"],
                            p["fit_once"],
                            p["dev_once"],
                            p["test_each"],
                            p["fit_all"],
                            p["dev_all_max"],
                            p["calibration_all"],
                            p["test_all"],
                            total,
                            meta["note"],
                        ]
                    )
