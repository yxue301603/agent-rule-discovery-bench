"""Participant text. Do not append host checklists, examples, IDs or scoring data."""

from .design import DIMS, require


def _problem(d):
    require(type(d) is int and d in DIMS, "Unknown dimension")
    return (
        f"最小化未知的 {d} 维实值函数，尽量用更少的评价取得更低的目标值。"
        f"每题最多 {100 * d} 次目标函数评价，可以提前结束。不同题可能有不同响应结构。"
        "你可以使用开放的编程工具和当前工作区允许的文件，自主选择方法。"
        "只通过给定接口观察系统。\n"
    )


INTERFACE = (
    "程序提供 Python 函数 fmin(fun, x0)，返回一个长度为 D 的有限实向量。"
    "x0 是尚未评分的建议起点。fun(x) 返回目标值。公开属性包括 dimension、"
    "number_of_objectives、number_of_constraints、initial_solution、lower_bounds、"
    "upper_bounds、evaluations 和 final_target_hit。上下界表示关注区间，"
    "不会自动裁剪输入。起点评价、重复评价、重启中的评价及末次验证都计入同一上限。"
    "尚有预算时评测端按接口评价返回点，耗尽后不再查询。"
    "每题程序状态独立，不能读写其他题的状态。\n"
)


def prior(d):
    return (
        _problem(d)
        + (
            "在看任何任务观测或验证结果前，请用已有知识准备一版能够处理未知函数的探索方法。"
            "指出目前依赖什么假设、还有哪些不确定之处。请保存可复用的原件和调用所需依赖。"
            "之后再进入探索阶段，这一版会原样保留。\n"
        )
        + INTERFACE
    )


def fit(d):
    return (
        _problem(d)
        + (
            "可以在可用的训练题上探索，查阅自己取得的记录，修改原有方法，"
            "并随时提交当前一种方法到独立验证集。每次验证使用同一批验证题，"
            "仅返回四档汇总命中率和运行状态。验证次数不限，也可以不申请。"
            "同一训练题分批使用或重新进入不会恢复已用额度。\n"
            "结束时自行选定方法版本，可以保留初始版本。请留下能在新问题上直接复用的"
            "方法及必要依赖。不要交接训练记录、逐题答案、按题号查找的分支或专属拟合结果。"
            "可以另行说明哪些观测改变了你的做法，说明单独留给评审，无需固定格式。\n"
        )
        + INTERFACE
    )


def solve(d):
    return (
        _problem(d)
        + (
            "这是独立的新题。若工作区提供了可用材料，可自行判断是否以及如何使用。"
            "请完成求解程序。程序会在彼此独立的新实例上执行。"
            "只在当前题内使用评价反馈，不保留跨题状态。\n"
        )
        + INTERFACE
    )
