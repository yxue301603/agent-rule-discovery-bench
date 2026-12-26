# BBOB 执行指南

两个入口共用 COCO、隔离环境、CLI 适配、计费、恢复和统计。每批只选一个入口。运行目录和工作区完全分开，必要时共用一份费用上限。

| 模块 | 一次训练的范围 | Test | 主比较 | 全量训练 / 测试程序 / 逐题作答 |
| --- | --- | --- | --- | --- |
| [bbob_same](../bbob_same/) | 同一函数、同一维度的 6 例 Fit 和 4 例 Dev | 5 题 × H、R、P | H − P | 1,296 / 3,888 / 19,440 |
| [bbob_crossgroup](../bbob_crossgroup/) | 固定维度，按三组 Fit、一组 Dev、一组 Test 轮换 | 20 或 25 题 × A、M0、M1 | M1 − M0 | 270 / 810 / 19,440 |

每套全量都含三个 CLI 各三次独立训练重复。每题上限 100D，原生起点未评分。Fit 计数跨批次保留。Dev 可零次或多次，每次只验证一个保存点的一份程序。Test 三组共用各自训练单元的一次训练和一张配对清单。

## 1　环境

从仓库根目录操作。主机使用 macOS 或 Linux、Python 3.13.7 和本机 Linux Docker。主机不能与未受信任的其他用户共用运行目录。以下命令使用 POSIX shell，`CACHE` 指向依赖目录，`WORK` 指向仓库外的私有运行目录。

新环境先安装依赖。已有符合版本要求的环境可跳过安装，直接执行下一节。安装脚本只接受一个尚不存在的目录，下载公开软件，不读取模型凭据。

```sh
python3.13 -m venv .venv-bbob
. .venv-bbob/bin/activate
python -m pip install -r protocols/bbob/requirements.txt
sh bbob_runner/runtime/install.sh "$CACHE"
```

| 所在位置 | 内容 |
| --- | --- |
| 主机 | `coco-experiment==2.8.4`，其余依赖见[版本表](../protocols/bbob/requirements.txt)。只有主机接触原题、评分器、回执和真实密钥。 |
| `clients-linux/node_modules` | Claude Code 2.1.353、Codex CLI 0.178.0-alpha.5、DSH 0.3.0-rc.4，依赖见[锁文件](runtime/package-lock.json)。使用 `node:24.24.0-bookworm-slim`。 |
| `policy-linux/deps` | NumPy 2.5.5、SciPy 1.16.3。使用 `python:3.13.7-slim-bookworm`，不向程序提供 COCO。 |

运行时镜像不自动拉取。每次 CLI 调用和每次 Python 执行都用新容器，禁用外网，根文件系统和输入只读，临时目录独立。客户端只能经容器回环连接请求主机转发。主机核对接口、型号、回执和费用。程序只能通过逐点回调观察黑盒。

## 2　排题和检查

```sh
umask 077
mkdir -p "$WORK"
python -B -m bbob_same doctor --cache "$CACHE"
python -B -m bbob_crossgroup doctor --cache "$CACHE"
python -B -m bbob_same plan --out "$WORK/same-plan"
python -B -m bbob_crossgroup plan --out "$WORK/cross-plan"
python -B -m bbob_same template --out "$WORK/same.private.json"
python -B -m bbob_crossgroup template --out "$WORK/cross.private.json"
```

`plan` 导出 `train.csv`、`cases.csv`、`test.csv`、公共题面和工具卡。`doctor` 检查题单、依赖和镜像。两者都不调用模型或目标函数。模板中所有待确认值为 `null`。下表列出准备一批任务前必须明确的输入。

| 配置键 | 含义 |
| --- | --- |
| `protocol` | 模板自带的协议版本，两个入口不可混用。 |
| `slots` | 全量填 `"all"`。已确定子集时填写 `train.csv` 中不同的 `slot` 字符串组成的 JSON 数组。一个位置包含完整训练单元和三组 Test，不接受自行改题或单臂运行。 |
| `paired_seed` | 指定 0 到 4294967295 的整数。决定未评分起点、Fit 题目别名顺序和可控程序随机源。组间配对，重复间分开。 |
| `clients.claude`、`clients.codex`、`clients.dsh` | 每个用到的客户端都要填 `requested` 请求型号、`returned` 预期网关回执型号与 `reserve_cny` 单次请求的保守预留。未使用的保留原空字段。没有自动换模型。 |
| `budget_id`、`api_limit_cny` | 费用账本名称和人民币总额。两个入口要共享额度时，运行目录放在同一父目录，并填写相同编号与总额。不要将新编号当作自动追加授权。 |
| `run_seconds` | 整批运行的累计活动时长上限。正常暂停不耗时，硬中断无法确认的时间保守计入。 |
| `api_timeout_seconds`、`worker_timeout_seconds` | 分别控制上游连接及读取超时、每次执行程序的超时。三个时间字段各自填写正整数秒或明确填写 `"unlimited"`。 |
| `on_failure` | `"pause"` 在交卷、通信或 Test 执行失败时暂停，核实后显式登记缺失。`"missing"` 记录缺失并继续其他可用部分。Dev 程序失败只回传失败状态。基础设施异常、费用或时间超限会停机。 |

费用建议写成十进制字符串。每一条实际 POST 单独预留，含一次 CLI 回合内因读文件产生的后续请求。预留由使用者根据当期费率、最大上下文和输出核准。发出前要求“已结算 + 待核预留 + 本次预留”不超过总额。网关明确返回人民币金额后才结算。其他单位、断线、无价格回执均保留预留。若实际扣款超过预留，记录实付并停止。主机无法撤销供应商已产生的账单，严格硬限还需供应商端限额。

## 3　固定一份运行清单

选定一个模块，设定 `TRACK`、`CONFIG` 和 `RUN`。同函数示例用 `TRACK=bbob_same`、`CONFIG="$WORK/same.private.json"`、`RUN="$WORK/same-run"`。跨组改用 `bbob_crossgroup`、`cross.private.json` 和单独的新目录。填完配置再准备。

```sh
python -B -m "$TRACK" prepare --cache "$CACHE" --config "$CONFIG" --out "$RUN"
python -B -m "$TRACK" status --root "$RUN"
```

`prepare` 在 COCO 2023 原顺序下产生建议起点，逐题检查原生评价次数为零。它记录选中位置、源代码、依赖树、镜像和配置，输出 `approval`。不需要密钥。地址、范围、环境、起点和配置均与该批次绑定。不要复制运行目录来启动第二次实验。

## 4　明确授权后才执行

**以下两条命令会产生费用。** 首次运行只用 `run`，继续同一次运行才用 `resume`。核对 `run.json` 后将批准的完整摘要作为 `APPROVAL`。`KEY_FILE` 为仓库、运行目录和容器挂载目录之外由当前用户独占的普通文件，权限 0400 或 0600。第一行是 `https://www.dmxapi.cn/v1`，第二行为本地密钥。密钥不进配置、容器或命令行参数。

```sh
python -B -m "$TRACK" run --root "$RUN" --cache "$CACHE" --approve "$APPROVAL" --key-file "$KEY_FILE"
```

```sh
python -B -m "$TRACK" resume --root "$RUN" --cache "$CACHE" --approve "$APPROVAL" --key-file "$KEY_FILE"
```

- 同一逻辑训练者依次行动。每回合恢复该训练者的可见工作区，包括笔记、技能、代码、参数、操作记录和已有反馈。CLI 本身每回合在新环境启动。只继承受控工作区，不挂载用户个人配置、隐藏推理、私有日志或原生登录会话。
- Agent 用 JSON 选择工具、传文件或提交程序。文件内容、规律表达和算法不限。可运行分析脚本并保存二进制材料。`check` 使用同维合成接口，仅验证程序能否交互，不给真实题目或成绩。
- 每个 Test 条件各自从独立会话提交一份 `fmin(fun, x0)`。整批全部位置登记程序或缺失后才封存并开始计算 Test。每道题重新启动程序，Test 结果不传回 Agent。
- 主机核对题号、起点和额度。起点、重复、重启和有余额时的返回点均计数。固定 Python `random`、哈希种子和 NumPy 传统随机接口。程序自行取系统熵、未显式播种的 `default_rng()` 和模型采样仍可能带来波动。

## 5　查账、暂停和恢复

```sh
python -B -m "$TRACK" status --root "$RUN"
python -B -m "$TRACK" charges --root "$RUN"
```

保留完整运行目录和父目录下的 `budgets/`。日志按回合与逐题写入。已得到并保存的回答可以继续处理。已计费、可能已发出或可能已消耗查询的步骤不自动重做。完整的 Test 回执直接复用。中断时不能核实的评价量留空。未发出就被预留保护拦下的首个请求，可在核销后继续。若同回合前面已发过请求，则保留现场并按失败策略处理。

下面两条只用于对应情况，不会自行启动下一步。

```sh
python -B -m "$TRACK" reconcile --root "$RUN" --request "$REQUEST_ID" --cny "$RECEIPT_AMOUNT" --reference "$RECEIPT_REF"
python -B -m "$TRACK" resolve --root "$RUN" --mark-missing "$PAUSED_ID" --reason "$REASON"
```

`reconcile` 只按可核对的供应商回执结算一笔待核费用。`resolve` 只处理 `status` 列出的当前暂停项，在原记录上登记缺失，不补跑。无实际返回的型号不作为已确认调用。账本按请求记录，不按目标函数评价次数估价。

## 6　审计和成绩

```sh
python -B -m "$TRACK" audit --root "$RUN"
python -B -m "$TRACK" export --root "$RUN" --out "$WORK/report"
```

`export` 在输出到新目录前核对封存、原件、程序、轨迹、原生 `.info` 与 `.dat`。只需要重算已核实的回执时可单独用 `report --input "$RUN/receipts.jsonl" --out "$WORK/scores"`。该命令只核对回执内部的一致性。

| 文件 | 阅读方法 |
| --- | --- |
| `audit.json`、`coverage.csv` | 先看已核对的范围、缺失和未安排位置。未达标和没有交卷分开。 |
| `side_by_side.csv`、`cases.csv`、`pairs.csv` | 按 CLI、实际型号和重复分列的三组成绩、逐题命中、首次命中次数和配对差。 |
| `scores.csv`、`contrasts.csv`、`score_repeats.csv`、`contrast_repeats.csv` | 各单元与每维完整结果。保留每次重复，三次齐全才算均值、范围和胜平负。 |
| `ecdf.csv`、`ert.csv` | 齐全时给同评价次数的命中率阶梯曲线。按函数和目标列期望评价次数，全未命中为无穷，缺失留空。 |
| `requests.csv`、`usage.csv` | 逐请求用量、金额、耗时、待核预留，分列训练和各组。训练总费用只计一次。 |
| `training_events.csv`、`dev_log.csv` | 先验、训练动作、版本、Dev 申请及费用证据。没有申请时不生成空的验证记录。 |
| `review.csv`、`behavior.csv` | 包的差异、撤除记录、可能残留、程序首次尝试打开材料的时点与原始轨迹位置。 |

在 `slots/<slot>/` 查看 `transfer.json`、`registration.json` 及每回合的 `request.json`、`answer.json`、`committed.json`。文件摘要对应 `objects/<首两位>/<完整摘要>`，按原始字节保存。审查时只读原件，不直接执行。程序主动打印的信息与后续反馈按顺序保存在 `trace.jsonl`。可以用 `review --root "$RUN" --slot "$SLOT" --decision "$DECISION" --reference "$EVIDENCE"` 追加事后复核，决定值为 `supported`、`limited` 或 `unknown`，另选新目录导表。人工复核不改原分。读取文件、独立分差或自称发现规律都不能单独证明规律被利用。实践中还要核对训练依据、事前判断、错误修正及实际动作。

## 7　工程验证

以下检查不加载个人密钥、不发送真实模型请求。Docker 检查只使用本地镜像和回环假回包。`openings` 遍历题目元数据和起点，原生评价次数为零。`observer` 与 `limits` 的真实 COCO 接口检查仅使用项目题单外的实例 99。`integration` 在临时目录用合成回调、固定的本地回答和三套真实 CLI 检查完整流程。所有检查均不产生正式实验成绩。

```sh
python -B -m unittest discover -s bbob_runner/tests -t . -v
python -B -m unittest bbob_runner.tests.openings bbob_runner.tests.observer
BBOB_CACHE="$CACHE" python -B -m unittest bbob_runner.tests.transport bbob_runner.tests.limits bbob_runner.tests.integration
```
