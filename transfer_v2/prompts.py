"""Produce the reviewed phase texts. Fetch no data, infer no provider settings."""

import json
from pathlib import Path

from preflight.projections import audit_common
from transfer_review.checks.common import REPO, require
from transfer_review.review import sha

from .handoff import instructions

HERE = Path(__file__).resolve().parent
PHASES = {
    "prior": "看 Fit 前",
    "fit": "开放 Fit",
    "dev": "申请 Dev",
    "freeze": "交接前",
    "solve": "正式解题",
}
KEYS = (
    "macro",
    "bbob",
    "alchemy",
    "pbo",
    "hpob",
    "boptest",
    "nab",
    "aslib",
    "movielens",
    "m4",
)
PUBLIC = "下文是原题在所有起点均公开的计分、领域知识和提交说明。"
EXTRA = {
    "macro": "对原始线长的历史最优值按原版锚点计分。过程占 70%，终点占 30%，同一电路先平均起点，再对电路等权。每次提交均占用一次，包括重复或修复兜底。",
    "bbob": "计分记录各档目标的首次命中和未命中。比较各维度在预算内的累计命中比例和到达目标所需评价数。一个实例的剩余额度不能转给其他实例。",
    "alchemy": "按整局奖励之和计分，再对不同局平均。局与局之间不得继续保留上局的可变状态。",
    "pbo": "每个问题从没有已评位串的状态开始。评测器记录达到目标所需的评价次数及预算内最好值。没有额外查询。",
    "hpob": "冻结程序可用所给的元训练表预拟合，不能查看当前组合完整的响应列。按搜索空间等权计算末步遗憾，并保留整条轨迹。每套起点重置。",
    "boptest": "不使用预测接口。首步给出初始化控制，首次推进后才会收到实测结果。不适用的峰值保持缺项。",
    "nab": "每条流各自重置。评测器分别按标准、低误报、低漏报计分，主要看标准偏好下的归一化总分。只向程序提供按顺序出现的观测。",
    "aslib": "按 Pre、Basic、KLB、CG 的顺序处理特征。若已预解或达到截止，不能再选求解器。否则选择一个求解器，按记录中的累计时间计分。非成功按 12,000 秒处理，以平均 PAR10 为准，越低越好。",
    "movielens": "仅使用提供的历史评分三列和待预测用户、电影对。按原顺序输出有限数值，不访问外部元数据。",
    "m4": "允许在本次可见的历史序列上整体拟合。各条序列按其频率和窗口长度输出全部预测。主要比较整体 OWA。",
}
FIT = {
    "macro": "5 张电路，每张两个起点。只读自己的提案与可见反馈，不可取得修复后的实际布局或参考锚点。",
    "bbob": "864 个独立实例。只读公开字段和合法查询反馈，不能取得真实函数、变换参数、最优值或逐点精度差。",
    "alchemy": "400 局。通过动作获得可见观测与奖励，不能读取真实规则记录或未来物品。",
    "pbo": "352 个实例。只返回变换后的外部目标值，不开放内部结果。",
    "hpob": "开放 758 张元训练表，包括原始恒定响应。顺序交互的预算只适用于验证和正式评测。",
    "boptest": "18 个建筑场景。可查看自己的交互记录和本场适用的指标，不读取隐藏状态或未来数据。",
    "nab": "23 条输入流。每条流结束后，训练者才可以查看该流的 Fit 标注窗口。执行中的程序仍须按顺序输出。",
    "aslib": "700 道训练题。可读取这些题的特征、费用、求解历史和状态。验证时只可用这批历史与当前合法特征。",
    "movielens": "60,000 条带标签训练评分，验证时使用相同训练评分预测另 20,000 条评分，不发逐条真值。",
    "m4": "100,000 条已截短的历史序列。可反复利用已开放的历史。不能查看各自验证窗口的真值。",
}
DEV = {
    "macro": "三张电路，每张两个起点。只返回按电路等权的综合分。",
    "bbob": "576 个实例。返回六个维度、四档精度（10、0.1、0.0001、10⁻⁸）在预算末的累计命中比例，共 24 个值。每项包含未命中。",
    "alchemy": "300 局。只返回平均整局回报。",
    "pbo": "352 个实例。只返回长度 64、625 在指定目标下各自的预算末命中比例，按长度汇总。",
    "hpob": "91 张验证表，恒定表的归一化遗憾记未定义。其余表按五套起点执行顺序接口。只回空间等权的末步遗憾和覆盖数。",
    "boptest": "21 个场景。返回每栋楼每项适用指标的场景均值和有效数，不合成总分。",
    "nab": "18 条验证流。评测器在验证流上联合校准，返回三个评分偏好的归一化总分。只在验证集选阈值。",
    "aslib": "351 道验证题。只返回全体验证题的平均 PAR10。",
    "movielens": "20,000 条评分。只返回整体 RMSE。",
    "m4": "100,000 条序列各一个预测窗口。只返回整体 sMAPE。",
}
ACCESS = "仅使用本次提供的本地资源与评测接口。不得读取其他会话、宿主数据或外网。评测中由程序本地决策，不得调用大模型。"
HISTORY = {
    "aslib": "正式执行时程序获得其余 1,051 道题的原生训练数据。当前题的求解成败和时间不可见。",
    "hpob": "正式执行时可用同一份 758 张元训练表，不得访问元验证和元测试的未查询响应。",
    "m4": "正式执行时所有序列都提供截至各自预测起点的完整原训练历史。",
    "movielens": "正式执行时有 80,000 条历史评分和 20,000 个待预测对，一次交齐。",
}


def messages(cache=None):
    md = (HERE / "PROTOCOL.md").read_text(encoding="utf-8")
    prompt = md.split("## 16　", 1)[1].split("## 17　")[0]
    prior, fit, freeze, solve = [
        "\n".join(
            line.removeprefix("> ").strip() for line in block.splitlines() if line.startswith("> ")
        )
        for block in prompt.split("### ")[1:]
    ]
    if not all((prior, fit, freeze, solve)):
        raise ValueError("协议中四段正文不完整")
    common_source = audit_common(cache) if cache is not None else None
    cards = json.loads((REPO / "preflight/cards.zh.json").read_bytes())
    result = {}
    for key in KEYS:
        card = cards[key]
        limits = card["limits"]
        if key == "aslib":
            limits = "每题最多 1,200 秒，包括获取特征的费用。缺失费用沿用原读取器的值 0。"
        if key == "movielens":
            limits = "一次交齐对应批次的预测。无逐行查询或根据评分更新预测的机会。"
        if key == "hpob":
            limits = limits.replace("每个测试起点", "每个顺序评测起点")
        paragraph = [
            card["task"],
            card["interface"],
            limits,
            EXTRA[key],
            card["deliverable"],
            ACCESS,
        ]
        if key == "macro" and common_source is not None:
            paragraph.append(PUBLIC + "\n" + common_source)
        common = "\n\n".join(paragraph)
        dev = "\n\n".join(
            (
                "每次提交均覆盖同一批完整验证题，至多两次。受理后扣除一次，包括程序自身失败。提交前登记候选程序及依赖、要检验的关系、预期和反例。",
                DEV[key],
                "运行中只向程序提供题内允许的反馈。训练者只收约定汇总或失败状态。收到反馈后标明哪些主张受到支持、哪些被推翻和哪些仍不明确。可回到剩余 Fit 修订，或结束训练。",
            )
        )
        training = "已开启 Fit。" + FIT[key]
        if key in {"macro", "bbob", "pbo", "boptest", "alchemy", "nab"}:
            training += "每个交互起点只可使用一遍规定额度，分批不重置、不跨题转让。可重读已有记录。"
        else:
            training += "可在开放的训练数据上反复计算，不得申请额外标签。"
        result[key] = (
            card["name"],
            {
                "prior": common + "\n\n" + prior,
                "fit": training
                + "\n\n"
                + (
                    fit
                    if key in {"macro", "bbob", "pbo", "boptest", "alchemy", "nab"}
                    else fit.replace("每个起点的累计上限见题面。", "可以在给定数据内反复试验。")
                )
                + "\n\n验证范围与反馈按以下约定执行。"
                + DEV[key]
                + "\n\n"
                + instructions(key),
                "dev": dev,
                "freeze": freeze
                + "\n\n"
                + instructions(key)
                + "\n\n看到验证结果后若修改说明或附件，须重新登记一个版本。选择原版时只在选版记录里写理由。"
                + "\n\n仅交一份最终指定的、已登记并通过接口自检的版本。可以指定先前版本。说明是否在验证集上运行过该版本。记录修改依据与已知反例，不按验证分数自动代选。",
                "solve": "\n\n".join(
                    filter(
                        None,
                        (
                            common,
                            HISTORY.get(key),
                            solve,
                            "交付前只能用所给的合成样例自检。交付后，每个独立评测单元从约定的初始状态开始，不能共享前一单元的可变状态。",
                        ),
                    )
                ),
            },
        )
    return result


def prompts(cache=None):
    """Without the native panels, only the 48 complete texts are available."""
    contents = {}
    expected = json.loads((HERE / "prompts.lock.json").read_bytes())
    require(set(expected) == {f"{t}/{p}" for t in KEYS for p in PHASES}, "Prompt inventory")
    for task, (_, phases) in messages(cache).items():
        require(set(phases) == set(PHASES), "Wrong phase set")
        for stage, value in phases.items():
            if cache is None and task == "macro" and stage in ("prior", "solve"):
                continue
            key = f"{task}/{stage}"
            raw = (value.strip() + "\n").encode()
            require(sha(raw) == expected[key], "Prompt content changed: " + key)
            contents[key] = raw
    return contents
