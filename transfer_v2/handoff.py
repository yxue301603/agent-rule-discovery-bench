"""Task-specific disclosures for the four-way handoff.

The trainer supplies the actual note and optional attachments at registration.
The reviewer classifies, but cannot add to, those bytes.  An accepted inventory
is not a semantic proof about arbitrary prose, weights or program behaviour.
"""

from base64 import b64encode
from dataclasses import asdict, dataclass, field
from types import MappingProxyType

from transfer_review.checks.common import require
from transfer_review.review import label, payload, text


@dataclass(frozen=True)
class Boundary:
    kind: str
    instruction: str

    @property
    def shared_state(self):
        return self.kind in ("dynamics", "performance")


BOUNDARIES = MappingProxyType(
    {
        "macro": Boundary(
            "structure",
            "可附结构公式和估计代码。电路特有的参数须从当前起点的已评布局和本题反馈重新估计。"
            "不传旧电路参数、坐标表或下一布局的选择器。",
        ),
        "bbob": Boundary(
            "structure",
            "可附结构公式和估计代码。实例特有的参数须从新题的预算内观测重新估计。"
            "不传旧实例参数、最优点或决定下一查询点的优化器。",
        ),
        "pbo": Boundary(
            "structure",
            "可附结构公式和估计代码。新目标特有的参数须从本题可见的外部值重新估计。"
            "不传旧函数的逐位参数、答案或选择下一位串的程序。",
        ),
        "alchemy": Boundary(
            "dynamics",
            "可附可检验的状态转移模型，预测给定动作后的可见结果。"
            "新局状态只能从本局观测推断。不传旧局机制表或直接决定动作的策略。",
        ),
        "boptest": Boundary(
            "dynamics",
            "可附预测给定控制输入后系统响应的模型。新场景从原接口重新开始。"
            "不传旧楼运行状态、未来实测或直接决定控制量的控制器。",
        ),
        "nab": Boundary(
            "dynamics",
            "可附正常行为的预测模型。每条新流重新初始化，只按可见前缀更新。"
            "不传异常分生成器、报警决定或校准阈值。最终打分交给新程序，阈值由评测端校准。",
        ),
        "hpob": Boundary(
            "performance",
            "可附可审查的配置表现预测模型及跨任务参数。新组合只用允许的起点与查询更新。"
            "不传逐题响应表、查询顺序或直接决定下一行的选择器。",
        ),
        "aslib": Boundary(
            "performance",
            "可附根据合法特征预测求解器耗时或超时风险的模型及跨任务参数。"
            "不传逐题结果、求解器选择表或直接输出最终选择的程序。",
        ),
        "movielens": Boundary(
            "refit",
            "可附结构、公式、估参方法和必要的拟合代码。需要估计的参数在执行时用各组共同提供的评分历史重新拟合。"
            "不传预拟合权重、用户或电影参数表、缓存预测或直接交卷的模型。",
        ),
        "m4": Boundary(
            "refit",
            "可附结构、公式、估参方法和必要的拟合代码。需要估计的参数在执行时用各组共同提供的截点前历史重新拟合。"
            "不传预拟合权重、逐序列状态、缓存预测或直接交卷的模型。",
        ),
    }
)


def instructions(task):
    """Training only. No solver hints, arm names, examples or hidden identifiers."""
    return (
        "如有可交接的规律，请在登记该版本时一并保存你写的可读说明。"
        "每条说明用稳定编号关联，写明适用条件与可见输入、预期结果、什么观测会推翻它。"
        "附件可选，标明对应说明、入口、输出、依赖和是否带有已拟合参数。"
        + BOUNDARIES[task].instruction
        + "上述限制同样适用于操作经验、依赖和缓存，不得换个位置保留副本。"
        "一般工具和通用流程分开存放。没有发现可直接说明，不必编造。"
    )


@dataclass(frozen=True)
class Claim:
    """Verbatim passages in a readable trainer-supplied entry, not host additions."""

    claim_id: str
    note: str
    condition: str
    prediction: str
    falsifier: str
    attachments: tuple[str, ...] = ()

    @property
    def files(self):
        return (self.note, *self.attachments)


@dataclass(frozen=True)
class Review:
    """Explicit host classification. State refers to reusable fitted model state."""

    role: str
    basis: tuple[str, ...]
    record: str
    kind: str
    state: str
    version: str = field(kw_only=True)
    needs: tuple[str, ...] = ()


def check_claims(entries, claims):
    require(type(claims) is tuple, "Register a fixed tuple of claims")
    known = set()
    for claim in claims:
        require(
            type(claim) is Claim and text(claim.claim_id) and claim.claim_id not in known,
            "Missing or duplicate claim identifier",
        )
        known.add(claim.claim_id)
        require(
            type(claim.attachments) is tuple
            and all(label(k) and k in entries for k in claim.files)
            and len(set(claim.files)) == len(claim.files),
            "Unknown or repeated claim file",
        )
        raw = entries[claim.note]
        require(type(raw) is bytes, "The note must be a registered file")
        note = raw.decode("utf-8")
        quotes = (claim.condition, claim.prediction, claim.falsifier)
        require(
            all(text(s) and s in note for s in quotes) and len({s.strip() for s in quotes}) > 1,
            "Each claim needs its conditions, prediction and falsifier in the supplied note",
        )
    return [asdict(c) for c in claims]


def review_inventory(task, entries, claims, reviews):
    """Validate the declared boundary before building any of A, P, R or H."""
    boundary = BOUNDARIES[task]
    require(set(entries) == set(reviews), "Review every registered file")
    claimed = {k for c in claims for k in c.files}
    notes = {c.note for c in claims}
    for name, review in reviews.items():
        require(
            type(review) is Review and text(review.version) and text(review.record),
            "Missing release review or version",
        )
        if review.role == "procedure":
            require(
                name not in claimed and review.kind == "procedure" and review.state == "none",
                "P cannot carry a claim, prediction module or fitted state",
            )
        else:
            require(review.role == "law" and name in claimed, "Unexplained law file")
            require(
                review.kind == boundary.kind or (review.kind == "note" and name in notes),
                "Wrong kind of law material for this task",
            )
            require(
                review.state == "none" or (review.state == "shared" and boundary.shared_state),
                "This task cannot inherit that fitted state",
            )
    return {
        "boundary": boundary.kind,
        "claims": check_claims(entries, claims),
        "classification": {k: {"kind": r.kind, "state": r.state} for k, r in sorted(reviews.items())},
    }


def package(program, view):
    """Transport a byte-exact inventory through the legacy one-file bridge.

    The worker is alone in a fresh offline container. The source is executed
    only there. Directory names, hashes, scope, reviewer and role stay outside.
    """
    payload(program)
    require(
        len(dict(view.entries)) == len(view.entries) and all(label(name) for name, _ in view.entries),
        "Invalid entries",
    )
    encoded = {name: b64encode(raw) for name, raw in view.entries}
    wrapper = f"""from base64 import b64decode as _decode
from pathlib import Path as _Path

_dir = _Path("materials")
_dir.mkdir()
for _name, _content in {encoded!r}.items():
    _file = _dir / _name
    _file.write_bytes(_decode(_content,validate=True))
    _file.chmod(0o444)
_dir.chmod(0o555)
exec(compile(_decode({b64encode(program)!r},validate=True), "submission.py", "exec"),globals())
"""
    return wrapper.encode()
