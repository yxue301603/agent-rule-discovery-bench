# 评测端怎样接入

本文给评测人员，不发给训练者或测试者。所有字段只约束主机的记录。Agent 不需要填写下列结构，也没有新增回合、时长、字数或验证次数限制。下文的文件名相对于[题单生成命令](README.md#生成题单)的输出目录。

## 从排题找到一次训练

`train.csv` 中的一行对应一位训练者。例 `codex-r2-k5-d05` 表示 Codex CLI、第 2 次独立重复、第 5 折、5 维。实际模型以客户端回执为准。用 `k5-d05` 在 `units.csv` 和 `cases.csv` 查完整范围。`cases.csv` 的排列用于查询，不能把排序当成规定探索顺序。

| 文件 | 用途和边界 |
| --- | --- |
| `design.json`、`summary.json`、`folds.csv` | 设计、规模和分组。可执行开关为关闭。没有预设费用和模型路由。 |
| `units.csv`、`cases.csv` | 30 个单元、3,888 个单元与题号组合。864 个 Fit 题号各在三折使用，576 个 Dev 和 720 个 Test 各只在一折使用。 |
| `train.csv`、`test.csv` | 270 个训练位置和 19,440 个测试作答位置。`pair_id` 由训练编号和题号组成，连接 A、M0、M1。 |
| `targets.csv`、`exposure.csv` | 51 个原始浮点阈值、Dev 所在四档，以及 720 个沿用原题号的说明。不能据旧题号推断具体模型看过什么。 |
| `prompts/dXX` | `before.txt` 用于未探索的训练者。`explore.txt` 给同一训练者。`solve.txt` 单独给三组，每个维度只有一份。 |
| `training_events.csv`、`dev_log.csv` | 记录原件、时间顺序和每次 Dev 的版本、状态、四档比例以及实际用量。按训练编号关联。 |
| `test_programs.csv`、`failures.csv` | 保存每份最终程序、收到的方法、共同环境和失败原因。已使用的评价与已发生费用照实保留。 |
| `usage.csv` | 每份模型回执或独立计量事件只记一次，合并前区分已付和待核。Dev 日志里的用量是核对项，不重复入账。 |
| `review.csv`、`behavior.csv` | 评审登记归因、改动、调用和行动证据。缺失证据如实留空并注明未知。 |

带有函数和组号的表、程序原件的摘要值、计分用阈值、真实文件路径、回执、模型凭证、复核材料只能放在评测端。不要把整个目录当作 Agent 工程目录。

## 对应执行代码

以下 `Training`、`FitChannel` 和 `Panel` 描述内存接口，可供单独接入。正式入口采用可恢复的磁盘记录。`bbob_runner/session.py` 保存先验、步骤和选版，`native.py` 与 `trials.py` 管理原生查询，`driver.py` 先登记所有单元再统一封存，`audit.py` 逐题复核。跨组题面、方法摘要、评分和 Test 登记使用本目录的 `prompts`、`handoff`、`metrics` 与 `records`。命令见[执行指南](../bbob_runner/README.md)。

## 训练端

1. 客户端绑定基础模型、公共工具和隔离工作区，记录实际模型。为本次训练建立 `Training(slot, model)`。发公共任务文字和正常工具说明。第一次开放 Fit 或 Dev 前调用 `prior(files)`，保留 M0 的原件和时间。`files` 是相对路径到原始字节的映射，主机负责编码。保存动作不能触发查询。没有收到原件就记缺失，不用后来版本补写。
2. 主机使用 `FitChannel(training, aliases)`。每个不含题号的句柄只对应本单元一道 Fit 题。句柄和映射由主机保留，不能让别的会话按顺序反推函数。首次打开调用 `opening(alias, obtain)`。主机的 `obtain(case)` 返回原生开局、评价回调和用于定位第 q 次评价的记录函数。必须使用该题原生起点和持续有效的独立计数器。重新进入只读取既有状态。
3. 只暴露 `point`、`batch`、`history` 所需的合法信息。批量按点扣费，保留已经得到的结果，预算耗尽立即停。训练者能只读自己的已得反馈。评测端持久保存点、目标值、原生序号和版本顺序。主机并行调用时，按题保护计数，不能让两个批次共用同一份余额。若工具中途中断，先依据原生日志核实已消费次数。
4. `save(files)` 保存候选方法。每次可用 `request(version, program_digest)` 登记本次 Dev 的版本与同一份程序。原生隔离环境在本单元的全部 Dev 题上各执行一次。`complete(request, rows)` 只返回状态和四档比例。失败通过 `failed(request, used_fe, private_reason)` 记录，参与者只得到失败状态。允许重新申请 Dev，不得自动重发中断的模型请求。申请次数与模型请求次数分别记录。
5. `choose(version)` 记录训练者主动选择，允许 v0 或其他旧版本。无选版用 `None`。主机永久保存所有原件、依赖和事件记录，不能用会话结束后的补写内容替换原件。`review` 仅作评审登记，不要求在交接前先证明科学价值。

评测主机应沿用项目已有版本接口的运行约束。方法包和 Dev 的候选程序有关联，但不是同一个概念。Dev 成绩只证明那一版组合曾被验证，不能单独归给其中某个模块。

## 交接与测试

1. 调用 `training.test_input(arm)` 取得共同题面与对应方法文件。A 可用 `independent(slot)` 单独构造，其他组的训练或交卷失败不会自动取消 A。M0、M1 原件相同时仍照实登记。不能人为改差 M0。
2. 主机只把 `Input.prompt` 和 `Input.files` 交给干净工作区。`write_materials` 要求全新的目录。不要暴露父目录、真实训练编号、条件名、评审说明、先前会话标识和其他组的文件。权限边界、依赖、附件元数据、符号链接和运行隔离由主机负责。保存文件的工具本身不是沙箱。
3. 同一单元、客户端、模型、重复下，每组独立产出一份程序。`fmin(fun, x0)` 在新实例上从头执行。程序可使用本题内新取得的观测，不能在实例间持久写入。程序在还剩评价次数时返回向量，主机按原接口评价该向量。起点、重复点和末次评价均计入题内额度。
4. 各条件使用相同的原版起点和可控策略随机源。`Panel(training, run, environment, starts)` 中 `starts` 是本单元每个 Test 原题号到 `Start(opening, seed)` 的映射。`opening` 为原生开局摘要，`seed` 来自事前配对清单。`environment` 标识共同工具和环境，不含方法文件。不要临时为某一组指定不同随机种子。
5. `register(arm, actual_model, program_digest)` 绑定已交卷程序。交卷失败用 `failure` 记录。`freeze()` 固定三份登记后才能接收原生结果。外层主机在查看任何 Test 表现前固定全轮安排，隔离所有折和重复。不能依据已看的 Test 修改其余折的训练、提示或选版。
6. 原生运行端提交并核实每道题的开局、调用轨迹和 COCO 观察记录后，调用 `panel.result(arm, native)`，缺失时用 `panel.absent(arm, case, reason, used_fe)`。`outstanding()` 是未结事项。把返回值各写成 UTF-8 JSONL 的一行，按事件写一次。不要将未核实的 Agent 自报成绩直接导入。无任何训练回执时，用独立组真实返回型号登记该组，其他组在失败日志中说明缺失。

## 原生记录口径

| 内容 | 说明 |
| --- | --- |
| 身份 | `protocol`、`run`、`slot`、`model`、`part`、`case`、`arm`、`status`。同一次报告仅接收一个运行批次。 |
| 已计分 | `status=scored`。`program` 是最终提交程序的摘要，`prompt` 是共同题面摘要，`method` 是所带方法的摘要，A 为 null。另存 `environment`、`opening`、`seed` 和 `metrics`。 |
| 原生指标 | `metrics.calls`、`limit`、`crossings`、可选 `first_hit`。`crossings` 每项为原生 .dat 的评价序号和截至该步的无噪声最优差值。必须取第三列，第一条评价序号为 1。不能拿目标值本身代替与最优值之差。 |
| 无有效记录 | `status=missing`，带 `reason` 和 `used_fe`，无法确认开销用 null。未达目标且有合法原生记录的题仍是已计分题。 |

已有主机使用 `case / part / program / opening / seed / metrics` 的原生记录形状。本文只复用这些字段和原始阈值。旧的全维度 Dev 汇总、固定客户端、四组投影和验证次数限制不适用于本方案。不要直接走历史入口，也不要跳过原运行环境中的权限、计费、隔离、冻结和回执验证。

## 真实回执到齐后的统计

```sh
python3 -B -m bbob_crossgroup report --input receipts.jsonl --out crossgroup_report
```

该命令只读已存在的主机回执，写入新的目录。没有回执时不生成成绩。对照同一训练编号、实际模型和同题起点。每个比较独立判定是否齐全。

| 输出 | 怎么看 |
| --- | --- |
| `coverage.csv` | 对照完整 810 份程序位置，分开已计分、登记缺失和未回报。 |
| `side_by_side.csv` | 按 CLI、实际型号、维度、留出组和重复号，把 A、M0、M1 原分、有效数、三项配对差、同包数和主比较胜平负排在同一行。 |
| `cases.csv`、`pairs.csv` | 逐题命中、实际评价、51 档首次命中次数、三种配对差和同包标记。未命中档次为空，区分整题状态。 |
| `scores.csv`、`contrasts.csv` | 每折和每维的原分与配对差。`all_24` 按 24 个函数等权。残缺面板不输出完整结论。 |
| `score_repeats.csv`、`contrast_repeats.csv` | 每个 CLI 与实际型号分开，保留三次原值，齐全时计算均值、最小值、最大值和分差胜平负。 |
| `ert.csv`、`ecdf.csv` | 前者按函数与目标列成功次数、成本和 ERT。后者只在有完整面板时写出命中率阶梯曲线，含 0 与 100D 两端。 |
| `summary.json` | 报告收到了多少条，不能替代原始轨迹或评审。 |

先检查 `coverage.csv`，再结合 `training_events.csv`、`review.csv` 和 `behavior.csv` 阅读成绩。汇总器不会自动判定出现了规律，也不会将模型调用费估成函数评价次数的固定倍数。
