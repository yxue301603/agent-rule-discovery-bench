"""Empty host-side reporting templates. No rows, assignments, thresholds or new metrics."""

import argparse
import csv
import io
from pathlib import Path

from transfer_review.checks.common import REPO, require, publish
from transfer_review.plan import read
from transfer_review.review import sha

SCOPE = ("配对编号", "任务", "范围或外折", "CLI", "CLI版本", "模型回执版本", "独立重复")
CONTEXT = (*SCOPE, "条件")
FORMS = {
    "训练与验证": (
        *SCOPE,
        "训练编号",
        "阶段",
        "提交编号",
        "程序版本",
        "依据记录",
        "原先已知",
        "新增主张或未知",
        "改动",
        "看反馈前的预期",
        "可能的反例",
        "登记时间",
        "反馈时间",
        "获准回传内容",
        "原生工作量",
        "单位",
        "修订或选版说明",
        "失败记录",
    ),
    "经验交接": (
        *CONTEXT,
        "训练编号",
        "冻结版本",
        "共同题面SHA256",
        "材料清单SHA256",
        "内容类型",
        "依赖",
        "来源证据",
        "内容与权限复核",
        "是否可构造",
        "最终程序SHA256",
        "冻结时间",
    ),
    "逐题明细": (
        *CONTEXT,
        "程序SHA256",
        "原生实例",
        "起点或种子",
        "官方分组",
        "指标",
        "单位",
        "原始值",
        "优劣方向",
        "原始起始信息",
        "原题预算",
        "实际用量",
        "用量单位",
        "命中或早停",
        "原生失败或技术状态",
        "缺失原因",
        "总耗时秒",
        "评测器记录位置",
        "轨迹位置",
    ),
    "使用证据": (
        *CONTEXT,
        "程序SHA256",
        "原生实例",
        "主张编号",
        "来源记录",
        "代码位置",
        "触发所需观测",
        "触发步",
        "动作或预测",
        "可见结果",
        "已有知识或新出现或证据不足",
        "是否触发及依据",
        "尚不能判断的部分",
    ),
    "逐对比较": (
        *SCOPE,
        "原生聚合层级",
        "配对实例范围",
        "起点范围",
        "指标",
        "单位",
        "优劣方向",
        "左条件",
        "右条件",
        "左原分",
        "右原分",
        "差值定义",
        "原始差值",
        "缺失或失败",
        "证据位置",
    ),
    "模型费用": (
        *CONTEXT,
        "训练编号",
        "阶段",
        "供应商",
        "请求编号或账单行",
        "调用时间",
        "重试关联编号",
        "计费项",
        "计费单位",
        "计费数量",
        "该单位单价",
        "币种",
        "实际账单金额",
        "费率依据",
        "回执位置",
    ),
}


def content(columns):
    data = io.StringIO(newline="")
    csv.writer(data).writerow(columns)
    return data.getvalue().encode("utf-8-sig")


def prepare(folder, verify=False):
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
    receipts = {}
    for key, cols in FORMS.items():
        name = key + ".csv"
        data = content(cols)
        receipts[name] = sha(data)
        file = folder / name
        if verify:
            require(file.read_bytes() == data, "Template already filled or altered: " + name)
        else:
            with file.open("xb") as f:
                f.write(data)
    summary = dict(
        files=receipts,
        rows=0,
        conditions_assigned=False,
        purpose="Reporting convenience only. No new settings or launch approval.",
    )
    if verify:
        require(read(folder / "templates.json") == summary, "Unexpected template manifest")
    else:
        publish(summary, folder / "templates.json")
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=REPO.parent / "bench-results/记录样表")
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    s = prepare(a.out.resolve(), a.verify)
    print(len(s["files"]), "templates", s["rows"], "rows")
