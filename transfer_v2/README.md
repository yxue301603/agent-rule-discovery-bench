# 评测代码与复现（v2 归档）

> 此页保留旧版设定，供查阅历史方法。请以[现行评测协议](../PROTOCOL.md)和 [BBOB 单元表](../BBOB_UNITS.csv) 为准。

[协议全文](PROTOCOL.md) · [PDF](PROTOCOL.pdf) · [任务设置与依据](DECISIONS.md) · [各任务可以传递的规律](HANDOFF.md) · [安装](SETUP.md) · [离线核查记录](VERIFICATION.md)

每个配对单元由一个训练者选定一版材料。四个新会话分别收到空目录（A）、操作经验（P）、规律（R）或两者的原样并集（H）。主比较是 **H 与 P**。同一单元的四组共用原生输入、起点、预算和评分器。

评测端保管索引、参考答案和运行记录。只向参测会话提供本阶段的题面、接口与允许读取的材料。下列命令都在仓库根目录运行，不调用模型或启动正式 Test。

## 离线检查

只需 Python 3.11 或更新版本的标准库，无需数据下载、网络、模型密钥或 Docker。

```bash
python3 -B -S -m transfer_v2 check
python3 -B -S -m unittest discover -s transfer_v2 -t .
python3 -B -S -m transfer_v2 rehearse
python3 -B -S -m transfer_v2.suite --out ../reference-check
```

- `check` 由原始索引重新计算划分和额度。无上游宏布局资源时复核 48 份文本，缺少含原生公共字段的 2 份。带缓存才能生成全部 50 份。
- `rehearse` 用明确标记的合成材料检查 90 个配对单元、360 份交接目录和 10 种异常或边界情形。无上游缓存时，宏布局使用合成题面占位。
- `suite` 默认只显示完整参考复现步骤。安装与数据准备参见[复现指南](SETUP.md)。常规交接检查关闭工具，使用容器内的模拟服务。另有[文件读取检查](VERIFICATION.md#三套客户端实际能读到哪些文件)，用固定工具调用确认新会话能拿到的内容。真实模型会不会主动查找、使用材料，仍需独立验证。

## 导出分阶段题面

按[安装与复现](SETUP.md)准备宏布局的公开字段后，指定缓存和一个尚不存在的输出目录。

```bash
python3 -B -S -m transfer_v2 prepare --cache ../bench-cache --out ../protocol-export
```

输出目录只供评测端使用。逐项和逐阶段分发题面，不要把整个目录交给解题会话。

| 路径 | 内容 |
|---|---|
| `host-prompts/` | 10 项任务各 5 份题面，分别用于先验、Fit、Dev、选版和解题 |
| `units.csv` | 10 项任务 × 3 套 CLI × 3 次独立重复，共 90 个配对单元 |
| `host-tables/` | 工作量表和 8 张记录表，涵盖登记、训练、交接、成绩、证据及成本 |
| `plan.json` | 任务划分、原生预算、四组条件和工作量上限 |

## 代码入口

| 环节 | 实现 | 评测端保留的证据 |
|---|---|---|
| 划分与题面 | [plan.py](plan.py)、[prompts.py](prompts.py)、[forms.py](forms.py) | 题面指纹、90 行配对登记、用量上限、逐题与费用表 |
| 训练与选择 | [training.py](training.py)、[feedback.py](feedback.py) | 先验、每个起点的消耗、版本指纹、提交前预测、回执、选版理由 |
| 规律交接 | [handoff.py](handoff.py)、[合成检查](handoff_probe.py) | 十项任务的许可范围、说明原文、关联附件、是否带拟合状态、评审版本 |
| 隔离交接 | [transport.py](transport.py)、[file_probe.py](file_probe.py)、[priority.py](priority.py) | 受控材料目录、模拟请求、读文件结果、固定程序动作对照 |
| 冻结 | [panel.py](panel.py) | 一项任务 36 个位置，包括缺失原因。NAB 每份程序单独锁阈值 |
| 规律证据 | [evidence.py](evidence.py) | 预测在前、观测在后。相同历史、候选、随机状态下比较原动作与去除规律后的动作 |
| 原分与比较 | [scores.py](scores.py) | 各 CLI、版本、重复和原生指标分别报分，保留缺失、无穷 ERT 和材料相同的记录 |
| 参考运行与回读 | [suite.py](suite.py)、[verify.py](verify.py) | 固定参考程序的输入、轨迹、程序指纹和原生计分检查 |

这些工具供评测端使用。材料里是否夹带规律、某个规律来自先验还是刚学到、各文件在移除其他模块后能否独立工作，需要结合内容和程序审查。文件指纹只能核对身份和完整性。

## 怎样读配对输出

`pair` 读取**已经按原任务规则聚合**的记录。仓库提供[合成示例](example-pairs.json)演示一种越低越好的指标。示例不属于任何真实模型，数字没有实验含义。

```bash
python3 -B -S -m transfer_v2 pair --input transfer_v2/example-pairs.json
```

每个任务、CLI、真实模型版本、原生聚合单位与指标都要保留三次记录。`scores` 写原分，`inputs` 写各组可读材料的指纹，`panels` 写含初始条件、题目和预算的评测清单指纹。`unit` 区分维度、目标、外折或建筑等。无分数填 `null` 并在 `missing` 说明原因。零命中的 ERT 写字符串 `"inf"`。

优先从已封存的 `Panel.score_row` 生成输入。`inputs` 取交接文件指纹，`frozen_ids` 另存对应程序的身份。即使 H 与 P 收到完全相同的文件，两份程序的编号也不同。

输出保留原分和四个配对比较，差值为正表示左侧条件更好。题目或预算不一致时不相减。材料相同的记录留在主表，并另报材料不同的子集。均值、范围与方向次数只计有限且可比的配对。不同任务之间不合成总分。

## 评测范围

先固定原生实例和起点，再排题序。同一重复三端四组配对，独立重复之间不继承训练成果。PBO 历史版本或目标尺度核不准时暂缓整项，保留其登记。若仅此项待核，其他九项对应 81 次训练、至多 162 次 Dev、324 份程序。BOPTEST 只作同版逐楼、逐指标比较。

`confirmed_design` 保存定稿设置。`review_only` 表示这些命令只做离线核查。实际模型标识和费用按正式运行记录填写。
