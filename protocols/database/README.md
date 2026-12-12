# CL-Bench Database Exploration 原版日程与离线复验

**结论**　保留为反馈学习和数据库迁移的诊断项目。可以核对官方分数和连续轨迹，但当前版本不能把公开的 Gain 全部归因于跨题记忆。本机按官方代码重放时，无历史基线和连续组对后 20 题使用了不同的数据库。这里保留上游行为及其限制，不自行修正数据、日程或评分。

## 可复现的范围

| 对象 | 依据与边界 |
| --- | --- |
| 任务 | [论文 §3、附录 A.4、B.1、B.8](https://arxiv.org/pdf/2606.05661)。[官方实现](https://github.com/pgasawa/continual-learning-bench/tree/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration)。只覆盖 Database Exploration 的完整默认日程，不代表其他五项任务 |
| 输入 | 两份上游题库、两份[官方数据库](https://huggingface.co/datasets/continual-learning-bench/database-exploration/tree/a0cc57eeb9a54f01c0490a1b46cb705b4e05aa19)。初始题库有 30 问，迁移题库有 20 问。官方取初始库前 20 问及迁移库全 20 问。不重抽，不将未选的 10 问另作测试集 |
| 分组与顺序 | [default](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration/schedules/default.json) 使用 schema_drift，[变体](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration/variants/schema_drift.json)的 seed 为 42，[上游函数](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration/task.py#L63-L78)据此结合 run_index 分别重排两个阶段。连续组先做 20 问，再切换数据库，第 21 问开头有一次变化提示。跨阶段需要更新先验 |
| 动作与预算 | 每题先给自然语言问题，可发 QUERY，再发 ANSWER。每题最多执行 15 次探索，SQL 报错和超时也消耗次数，ANSWER 不计查询。第 15 次后仍可回答，发第 16 次 QUERY 则直接触发超预算。普通查询结果最多显示 50 行，SQL 执行通过 SQLite 进度回调限约 10 秒，特殊命令显示规则另见[源码](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration/task.py) |
| 停止与反馈 | 回答、超预算或收到超时标记结束当前题，40 题完成日程。未知动作仅返回错误，无统一总轮数或总时长保证。失败时上游反馈会给已结束题的参考答案与 SQL。正确时确认答案。60 秒是任务声明的响应参数，[共用执行循环](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/runtime/runner.py)未调用该任务的超时钩子。不得把它写成已执行的全局硬截止 |
| 评分 | 每题以原生答案校验结果为准。正确时遗憾为实际探索次数，否则为 15。上游按单题 `round(1 - regret / 15, 4)` 记录奖励。论文报告每条日程累计奖励（上限 40）及按实例 ID 匹配的累计增益。代码的 `result.score` 是单题奖励均值，`final_cumulative_mean_gain` 是平均增益，保留各自的舍入方式。按未舍入遗憾计算时末位可能不同 |
| 原生重复 | 默认最大并发 12。每系统 5 条连续日程、1 组 40 个独立无历史实例。论文的 Codex 系统只做 1 条连续日程。常规每系统 240 个实例位置，理论最多执行 3,600 次探索。每次查询与模型请求、输出令牌、时间及 API 账单不等价 |
| 研究边界 | 同一阶段的后续问题可利用前题的结构知识。迁移后考察修正。错误反馈本身有监督信息，当前结果无法区分自主发现与使用已揭示的规则。CLI 带历史、无历史、提示消融及项目外层重复不能擅自相乘 |

## 运行

以下命令从本仓库根目录执行，例子使用 PowerShell。使用 Python 3.13、Git 和 uv。本机用 uv 0.13.15，Python 3.13.7。上游提供 Apache-2.0 代码，数据使用另遵上游条款。将依赖、原始题库、动作、参考答案和日志保留在本仓库外。原始存档含题目和参考答案，不得将其放入模型上下文或训练语料。

```powershell
$Up = Join-Path (Split-Path -Parent (Get-Location).Path) 'clbench-db-5f8c50e'
git -c core.autocrlf=false clone --no-checkout https://github.com/pgasawa/continual-learning-bench.git $Up
git -C $Up -c core.autocrlf=false checkout --detach 5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26
python -I -B -X utf8 protocols/database/test_database.py
python -I -B -X utf8 protocols/database/run.py audit --upstream $Up
uv sync --project $Up --python 3.13 --frozen --no-dev --extra database_exploration
$Py = Join-Path $Up '.venv/Scripts/python.exe'
& $Py -I -B -X utf8 protocols/database/run.py fetch-data --upstream $Up
& $Py -I -B -X utf8 protocols/database/run.py check --upstream $Up
& $Py -I -B -X utf8 protocols/database/run.py replay --upstream $Up
```

Linux/macOS 使用上游目录内的 `.venv/bin/python`。四个子命令的职责如下。

- `audit` 只读上游完整代码副本中的 12 套发布记录，核对 56 条连续日程和 12 套独立基线共 2,720 个实例位置。按 ID 匹配结果，复算论文尺度的分数。此步和单元测试可用 Python 3.11+ 标准库，不需要数据库或模型服务。
- `fetch-data` 只下载上述固定修订的两份 SQLite，共 830,058,496 字节。命令对照 Hugging Face 文件 SHA-256 校验，已有文件不覆盖。已通过官方 `clbench setup database_exploration` 下载且摘要相同时可跳过。签名下载链接和访问令牌不写入结果。
- `check` 校验源文件、依赖锁、题库、存档和两个数据库。源文件及存档摘要按上游相对路径字典序，将 UTF-8 路径、零字节、文件 SHA-256 原始字节串依次拼接后再取 SHA-256。源文件范围为 `src/`（排除 `__pycache__`）、`.python-version`、`pyproject.toml`、`uv.lock` 和两份题库。使用 LF 原始内容。摘要不匹配时，应另建干净固定版本的副本。
- `replay` 校验输入，逐条重放上游 ICL GPT-5.4 官方存档的一套完整实验。直接使用上游 DatabaseExploration、run_task 和聚合函数，按原规则重置和切换。按顺序执行每个原生工作单元，回放不复刻原并发、时延或模型请求。额外核对活动数据库副本的字节哈希。独立基线按单题复制数据库，整套一次约写临时数据 20 GB，逐次释放，不宜反复执行。仅 `fetch-data` 需要在脚本内联网。新安装与迁移到新主机时须另计下载和磁盘消耗。

## 复验结果

[本地核验摘要](verification.json)只保留统计和摘要值。调用模型次数为 0。上游档案是既有公开实验，不能作本项目新增模型成绩。

| 核验点 | 本次观察 | 能说明什么 |
| --- | --- | --- |
| 发布档案 | 12 套系统。全部通过实例 ID、遗憾、奖励、阶段成员、提示位置、汇总复算 | 归档内部算术可复核，未在 12 个系统上重新推理 |
| 完整原生回放 | ICL GPT-5.4 的 40 个独立实例和 5 × 40 个连续实例。754 次 QUERY、240 次 ANSWER。240 个逐题结果、终局反馈、汇总分全部相符 | 在固定动作下可复现评分。答案来自存档。即使前一步有差异，下一步仍读存档，不能说明同一个模型会做出同一决策 |
| 中间结果 | 754 次 QUERY 中 26 次返回文字与存档不同。发布记录中有 50 次 SQL 超时 | **严格复验未通过**。保留非零退出状态，不放宽原生 10 秒限制，不能将全部差异直接归因于硬件 |
| 活动库哈希 | 40 份独立基线均为初始库。5 条连续日程的初始库和迁移库各验证 5 次 | 两组按 ID 配对后仍有 20 道题的数据库不一致。下述对照限制在当前代码与固定数据上成立 |

[论文附录 B.8 表 5](https://arxiv.org/pdf/2606.05661#page=26) 的 ICL GPT-5.4 五轮累计奖励为 13.880 ± 1.715，累计增益为 8.347 ± 1.715，误差项是跨轮标准误。按存档四位小数奖励复算的均值分别为 13.8797、8.3464，独立基线累计奖励 5.5333。仅为核对舍入差异，按原始遗憾代入同一公式、延后舍入，得到 13.880 和 8.347。单轮只有一次观测时不能给跨轮标准误。五轮共享同一独立基线，标准误也不包含重新抽取基线的变动。

程序遇到输入缺失、顺序或成绩不符时失败退出。若仅观察文本不同，仍输出 JSON，`exact_observations=false`，Python 退出码为 2。可在 PowerShell 直接查看 `$LASTEXITCODE`。机器负载、SQLite 版本与 SQL 超时可影响返回值，复验时不要将本机差异次数作为验收阈值。

### 独立 SQL 排障

第二次检查只读两个固定数据库，逐条检查同一存档的 754 次探索。分别为每条独立记录或连续日程建立 SQLite 只读连接，按上表验证过的阶段切换，启用 `PRAGMA query_only=ON`。按存档的 `queries_used` 还原当题已用次数，对原始 QUERY 调用上游 `_handle_query`，对比反馈文本和超时标记。只读检查未重放 ANSWER，未计算成绩，不能替代完整回放。

720 条反馈文字相同，含 674 次正常结果、14 次其他错误和 32 次超时。其余 34 条里，18 条在存档超时而本机正常返回，16 条相反。两次独立检查的差异计数不同，说明 SQL 超时会影响重放。第一次完整回放只记录了差异总数，无法据此认定当时 26 条差异的逐条原因。

## 为什么暂不用于跨题增益主结论

1. [独立基线 worker](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/runs/baseline.py#L40-L65) 每题新建任务。[初始化](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/interface.py#L480-L484) 先打开初始库，随后只激活第 i 个问题，选到迁移后问题时也如此。
2. [状态更新](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration/task.py#L277-L283) 要求当前问题完成且整条日程尚未结束。[换库条件](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/database_exploration/task.py#L819-L830) 还要求已有 20 题。一个独立实例无法满足。12 套存档的独立基线均无迁移提示，56 条连续日程均在第 21 题出现提示。原档没有记录活动库字节哈希，实际库内容的直接证据来自本机复验。
3. [官方聚合](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/trace_metrics.py) 可按题号配对，但不能消除环境差异。两组差值混合了历史、反馈、库版本和迁移提示的作用。不能由此断言增益方向或幅度有多少来自记忆。
4. 这条日程适合观察同库后续题和迁移后的行为。没有独立训练集、隐藏测试集、远迁移组、显式规则产物或规则消融。每轮题目集合相同，仅组内顺序变化。不能把多个重复当成从未见过的新题，也不能用本协议给规则本身评分。
5. [官方 ICL 适配器](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/systems/icl/system.py#L100-L139) 从 `query.prompt` 组装用户消息，任务内部的 `db_path` 等元数据、题库和完整轨迹不应交给待测模型。已结束题的错误反馈仍含参考答案和 SQL。公开数据无法排除模型预训练污染。能访问文件系统的工具代理还需独立验证隔离，现有结果不提供无泄漏证明。

保留当前版作原样诊断。若上游发布修订版，另行固定提交，复查两组同题对应的数据库与提示并单独报告。自行更换基线数据库、删除后半程、另划训练测试、屏蔽原生反馈或导入其他 CLI 都会改变实验，须先获批准。

## 上游模型入口

仅供日后获准时使用。在上游仓库根目录，激活对应虚拟环境后运行。追加 `--dry-run` 只解析参数，本次已核对结果为 ICL、Database Exploration、5 轮、最多 12 个 worker、permute，并确认入口跳过执行。正式调用示例仅作文档保留，本次未执行。

```text
clbench run database_exploration --system icl --schedule default --system.model gpt-5.4
```

正式调用需要模型服务凭据，会向供应商提交任务内容并计费。[上游 ICL 默认配置](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/systems/icl/system.py#L43-L55) 为 `provider_mode=auto`、`openai_store=True`。授权和存储策略须在调用前确认。完整输入输出、独立基线、各轮交互、逐题结果、聚合、用量与时间在上游私有运行目录保存，仅发布脱敏汇总。
