"""Build the project report's two worked examples from the recorded observations."""

import argparse
import json
from pathlib import Path
from transfer_review.checks.common import REPO, require, rows
from .trace_check import review

DOCUMENT = "两段参考轨迹.html"


def dataset(home):
    folder = home / "bench-results/trace-reference"
    result = review(home, folder, verify=True)
    cases = result["macro"]["cases"]
    data = {r["case"]: dict(start=r["initial"], scope=r["stage"], observations=[]) for r in cases}
    for r in rows(folder / "宏布局参考轨迹.csv"):
        k = r["原电路"] + "/" + r["起点种子"]
        values = data[k]["observations"]
        require(
            int(r["新增评价序号"]) == len(values) + 1 and r["按种子与参数边界可复现"] == "是",
            "Incorrect reference order",
        )
        values.append(float(r["观测 HPWL"]))
    for item in cases:
        x = data[item["case"]]
        require(
            len(x["observations"]) == 200 and min(x["start"], min(x["observations"])) == item["final"],
            "Missing reference observations",
        )
    return dict(macro=data, bbob=result["bbob"]["observations"])


def render(home):
    data = json.dumps(dataset(home), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    source = Path(__file__).with_name("trace.template").read_text()
    require("<" not in data and source.count("{{TRACE}}") == 1, "Invalid trace template")
    (home / DOCUMENT).write_text(source.replace("{{TRACE}}", data), encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    render(p.parse_args().home.resolve())
