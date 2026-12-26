"""Only this tool card, the public question and a single workspace enter a CLI."""

from __future__ import annotations

import json
import re

from bbob_crossgroup import prompts

from .store import Invalid, pack

COMMON = """
工作区在 /input/materials/。用本地只读工具读取完整路径，或用下列动作操作文件。
每回合只输出一个 JSON 对象。op 为动作名。可在同一个对象附 files 一次新增或覆盖多个文件，
键是相对路径，值为完整文本或 {"base64":"..."}。可附 remove 路径列表删除自己的文件。
可附 note 写下思路，随工作区保存。内容与表达方式自定。对话操作和结果按顺序写入 dialog/，
note 写入 notes/。这些记录及 observations/、validation/、analysis/ 为只读。可跨回合使用文件。
{"op":"write","files":{"name":"文件内容"}}
{"op":"read","path":"name"} 读取文本。二进制可用分析程序读取。
{"op":"analyze","program":"script.py"} 在隔离 Python 中运行，用 print 输出，
可调用 export_file(相对路径, 文本或字节) 保存生成的文件。分析时没有目标函数。
{"op":"check","program":"main.py"} 用合成接口自检，仅检查运行状态，不给真实题目或成绩。
{"op":"abandon"} 放弃本会话。
程序均使用 Python 3.13、NumPy、SciPy，不能联网。以工作区相对路径指定 program。
程序可以从 materials/ 读取同一批文件，也可从其根目录 import。每次运行仅临时目录可写。
"""
PRIOR = """
{"op":"prior","method":["文件路径"]} 固定初始方法及依赖。可在同一动作附 files。
若确实没有方法可传，method 可为空列表。此后不能补写初始方法。"""
SAME_PRIOR = """
{"op":"prior"} 固定当前工作区和先验。可在同一动作附 files 和 note。"""
FIT = """
训练题由工作区中给出的临时编号识别。每次只操作一道，可多次切换和分批查询。
{"op":"open","id":"t1"} 查看起点和剩余额度，不消耗评价。
{"op":"fit","id":"t1","points":[[...],[...]]} 按序评价。也可用 point 给出单点。
{"op":"fit","id":"t1","program":"main.py"} 在本题执行 fmin。可附 take 限定这批最多评价多少次。
已有次数计入 fun.evaluations。返回点评价也计入本批和本题总额。已得记录保留在 observations/。
{"op":"dev","version":"v1"} 申请一次完整验证。版本须有通过自检的程序。只返状态与四档命中率。
{"op":"select","version":"v1"} 确定要交接的已保存版本并结束训练。不会自动选择最高分。
"""
CROSS_SAVE = """
{"op":"save","method":["相对路径"]} 只列可复用方法及依赖路径，不带原始题目、历史或验证记录。
若要做验证可附 program，或在 dev 动作指定该版本中保存的程序。v0 是最初固定的版本。"""
SAME_SAVE = """
{"op":"save","program":"main.py","rules":["相对路径"]} 自检通过后保存完整工作区。
请标出你总结的规律所在文件，载体和形式自定。没有则 rules 用空列表。可以附以下字段。
dependencies 列出单独使用它必需的依赖。copies 列出其它副本，包括笔记或分析输出中的副本。
移除规律时一般只撤掉 rules 与 copies。混合文件可以用 restore 指定撤回到哪个既有版本，
如 {"tool.py":"v0"}，或用 erase 指定应删除的唯一原文片段，如 {"note.txt":["原文"]}。
保留无关操作能力。若无法分离，标记 inseparable 为 true。选版只使用该保存点的状态。
"""
TEST = """
{"op":"submit","program":"main.py"} 提交完整工作区中的求解程序。可同时附 files。
没有真实题目预览或成绩反馈。"""


def question(track, role, d):
    text = {"prior": prompts.prior, "fit": prompts.fit, "test": prompts.solve}[role](d)
    if track == "same":
        text = text.replace("不同题可能有不同响应结构。", "")
        if role == "fit":
            text = text.split("结束时自行选定")[0] + (
                "结束时选定一个通过自检的保存点，保留可复用的经验和你总结的规律。"
                "可以另行说明哪些观测改变了你的做法，无需固定格式。\n" + prompts.INTERFACE
            )
    return text


def role(state):
    if state["kind"] != "train":
        return "test"
    return "fit" if state["versions"] else "prior"


def card(track, stage):
    if stage == "test":
        return COMMON + TEST
    if stage == "prior":
        return COMMON + (PRIOR if track == "cross" else SAME_PRIOR)
    return COMMON + FIT + (CROSS_SAVE if track == "cross" else SAME_SAVE)


def prompt(track, slot, state):
    stage = role(state)
    context = {"workspace": sorted(state["files"]), "last": state["feedback"]}
    if stage == "fit":
        context.update(
            versions=list(state["versions"]),
            available={k: slot.unit.cap - v for k, v in state["used"].items()},
        )
    return (
        question(track, stage, slot.unit.dimension)
        + card(track, stage)
        + "\n"
        + pack(context).decode()
    )


def action(text):
    def unique(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError
            out[k] = v
        return out

    try:
        content = text.strip()
        fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL)
        x = json.loads(fence[1] if fence else content, object_pairs_hook=unique)
        pack(x)
        if (
            type(x) is not dict
            or type(x.get("op")) is not str
            or type(x.get("note", "")) is not str
        ):
            raise ValueError
        return x
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise Invalid("请仅输出一个合法 JSON 动作，包含 op。") from None
