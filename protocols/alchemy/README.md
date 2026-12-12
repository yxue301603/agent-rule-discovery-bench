# Symbolic Alchemy 固定评测集

这条路径检验同一局内跨轮推断与利用隐藏规律的能力。每局从官方记录载入化学规则，轮次之间刷新物品，前几轮的试药结果可影响后续选择。总回报也受单轮搜索与既有策略影响，仅凭分数无法断定模型自主发现了规律。

## 选择哪一版

使用 DeepMind [官方教程的 Evaluation Episodes 和 Plotting performance](https://github.com/google-deepmind/dm_alchemy/blob/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0/examples/AlchemyGettingStarted.ipynb)，直接加载随仓库发布的全部固定题目。使用 [Wang 等，NeurIPS 2021](https://datasets-benchmarks-proceedings.neurips.cc/paper_files/paper/2021/file/a3f390d88e4c41f2747bfa2f1b5f87db-Paper-round2.pdf) 第 3.3、4.1 节、表 1 和[附录 A.2](https://openreview.net/attachment?id=eZu4BZxlRnX&name=supplementary_material#page=3) 的交互、样本量与回报口径。仅运行符号任务，不启动 Unity 或 Docker 服务，不需要 GPU。

| 项目 | 固定约定 |
| --- | --- |
| 原始材料 | [dm_alchemy 提交 68a2625](https://github.com/google-deepmind/dm_alchemy/tree/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0)，随附 1,000 组化学规则和各轮物品。逐组调用 `get_symbolic_alchemy_fixed` |
| 起点与顺序 | 按官方文件顺序，使用 `reset()` 返回的 FIRST 观测。无需用户提供环境种子，不做人工训练测试切分，不附加初始样例 |
| 记忆 | 同一局内连续 10 轮，策略可记住本局过去的观测、动作和奖励。每局重新启动同一份固定策略，用新的程序状态处理下一局。评估期间不更新模型权重 |
| 动作与反馈 | [官方整数动作与观测](https://github.com/google-deepmind/dm_alchemy/blob/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0/dm_alchemy/symbolic_alchemy.py)。每轮 3 颗石头与 12 瓶药剂。策略接收原始 `dm_env.TimeStep` 字段，选择 0 至 39 的一个整数。每次只调用一次 `env.step` |
| 停止 | 每轮固定 20 步，每局 200 步，最后收到 LAST。计入空操作、对已消耗物品的尝试及第 20 步的回报。无提前结束动作，无自动代交 |
| 官方评分 | [ScoreTracker](https://github.com/google-deepmind/dm_alchemy/blob/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0/dm_alchemy/symbolic_alchemy_trackers.py) 的 `per_trial` 逐轮求和，报告 1,000 局未折扣回报的算术均值，越高越好。附带局间标准误，明确以样本标准差除以 √1000 计算。论文未细列方差分母 |
| 运行量 | 一套共 10,000 轮，200,000 个环境动作。项目对照若按三套 CLI × 三类提示 × 三次独立重复跑全集，合计 27,000 局、5,400,000 个环境动作。项目乘数与论文评测规模分开统计，动作数不能直接折算成模型请求次数或价格 |

**固定题与生成器需分开。** [通用任务说明](https://github.com/google-deepmind/dm_alchemy/blob/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0/docs/index.md) 描述可旋转的随机生成分布。官方教程读取的固定文件是 `chemistries/perceptual_mapping_randomized_with_random_bottleneck/chemistries`。按原始 Protobuf 复核，1,000 份题目各不相同，包含 920 种序列化化学规则，旋转角记录均为零。相同规则可能跨局重复，不能宣称覆盖 1,000 种不同规则。驱动严格保留文件内容。按指定种子重采样并允许提前结束的旧实验不能与此处的分数直接对标。

## 离线复现

从本仓库根目录运行，以下以 Windows PowerShell 和独立的 64 位 CPython 3.11 环境为例。脚本文件、数据和输出目录都支持含空格的路径。激活虚拟环境后，其他平台可使用相同的 Python 命令，本文记录的实际核验平台为 Windows x64。

```powershell
py -3.11 -m venv .venv-alchemy
.\.venv-alchemy\Scripts\python.exe -m pip install --only-binary=:all: -r protocols/alchemy/requirements.txt
.\.venv-alchemy\Scripts\python.exe -m pip check
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache prepare
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/checks.py --cache tmp/alchemy-cache --upstream
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache reference --name ideal_observer --output tmp/alchemy-runs/ideal_observer
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache verify --input tmp/alchemy-runs/ideal_observer
```

若没有 `py` 启动器，第一条命令可用独立的 CPython 3.11 可执行文件替换 `py -3.11`。依赖固定为 NumPy 1.23.5 等版本，上游部分可选模块仍调用 `np.stack(generator)`，新版 NumPy 会报错。安装依赖与冷缓存首次准备需要联网。准备程序支持 `prepare --archive <原始压缩包>`，可在其他机器预下载[固定提交 ZIP](https://codeload.github.com/google-deepmind/dm_alchemy/zip/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0) 后离线导入。依赖也可预先用同平台的 `pip download --only-binary=:all: -r protocols/alchemy/requirements.txt -d wheelhouse` 保存，再用 `pip install --no-index --find-links wheelhouse -r protocols/alchemy/requirements.txt` 安装。上游安装脚本依赖 Python 3.12 起移除的 `imp` 等接口。这里将上游源码完整解包，单独编译上游 Protobuf 描述，不修改评价代码。[assets.py](assets.py) 记录并检查压缩包、源文件、生成绑定和题库 SHA-256。已有缓存先校验，发生变化时拒绝使用，另选全新缓存目录重新准备。

`checks.py` 默认检查数据规模、轮次边界、奖励归属、整数动作、外部策略进程、错误处理、缓存与结果校验。加 `--upstream` 一并执行上游八个 Python 测试模块。测试排除了需要实际 3D 运行时的 `load_from_disk_test` 和 `load_from_docker_test`。驱动没有截短题量、选择有利实例、调整次数或额外给出化学规则的开关。

## 外部策略接口

这是把原生环境接到本地可信 Python 程序的传输接口。策略给出的整数直接进入上游 `step`。不设模型提示词、额外工具、重试、裁判、时间上限、模型查询配额或文本摘要。下面的 `noop.py` 与上游 `NoOpBot` 一样，只返回空操作，供检查进程、观测与评分链路。请为每次运行指定全新的输出目录。

```powershell
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache policy --file protocols/alchemy/noop.py --output tmp/alchemy-runs/noop
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache verify --input tmp/alchemy-runs/noop --file protocols/alchemy/noop.py
```

- 每局将同一份单文件策略复制到临时工作目录，用当前解释器的 `-I -B -u` 参数启动独立进程。传递的环境变量限系统路径、临时路径与语言设置。**仅可运行审核过的可信本地程序**。独立进程不提供文件系统或网络隔离，不能保证任意代码无法访问宿主机。正式接入不可信策略前应单独提供受限执行环境，不向策略挂载题库、评测代码、参考档案、历史结果或凭据，禁用跨局存储。
- 策略通过标准输入接收每行一个 JSON 对象，字段与上游一致。`step_type` 为 0、1、2 时分别代表 FIRST、MID、LAST。`reward` 和 `discount` 在 FIRST 为 `null`。`observation` 只有一项 `symbolic_obs`，逐元素保留 39 个 float32 的数值。不会附加局号、题库路径、潜变量、图、可行动作掩码、推荐动作或未来物品。
- 前 15 项是三个石头槽，每槽依次包含三维外观坐标、价值指示（原始价值除以 3）和已使用标记。后 24 项为十二个药剂槽，每槽依次包含归一化可见药剂类型（类型索引除以 3 再减 1）和已使用标记。标记为 1 时对应物品已不在场。石头入锅时，原始价值 −3、−1、1、3 分别对应奖励 −3、−1、1、15。实际奖励由上游计算。
- 每次 FIRST 或 MID 后，策略向标准输出写一行 JSON 整数并刷新。以零起始的石头槽 `s=0..2` 和药剂槽 `p=0..11` 编码，`0` 为空操作，`1+13*s` 为石头入锅，`2+13*s+p` 为使用药剂。第 20 步的奖励属于本轮，随之返回的观测会进入下一轮或抵达终点。每局共接收 201 行，输出 200 行，收到 LAST 后正常退出，不再答复。
- 非整数、越界、少答、多答、非零退出均中止本次运行，不打替代分。若进程阻塞，操作者可手动中止，未完成的结果不能计入评测。驱动不会自行更改无效物品槽的动作。官方有效的空操作与无效物品尝试都会消耗步数。

成功后 `episodes.jsonl` 包含每局序号、10 轮回报与局总回报，本地策略另存全部整数动作。`summary.json` 包含评分、上游版本、题库与逐局结果的 SHA-256，以及策略文件哈希或回放档名称。只在完成 1,000 局后生成汇总。审核命令 `verify` 用原环境逐步重算完整动作及每轮回报，对照汇总。对于参考档，首次运行使用上游 `ReplayBot`，审核走独立的整数动作入口。其事件档只记录有效物品交互，按照上游回放顺序重放并用空操作补足本轮，所以不能据此推断原代理的逐帧耗时。对于策略，审核从日志重新评分，附加 `--file` 会再比对源码哈希。审核不重新执行策略，也不能单凭本地文件哈希证明运行者身份、动作来源或程序未读外部文件。

## 官方附加参考档

[官方教程](https://github.com/google-deepmind/dm_alchemy/blob/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0/examples/AlchemyGettingStarted.ipynb) 另提供 [agent_events.tar.gz](https://storage.googleapis.com/dm-alchemy/agent_events.tar.gz)。该文件只用于补充核对上游策略，与执行固定题库无关。GitHub 内的 `baseline`、`belief_state_predict`、`ground_truth_predict` 逐字节对应附加包的 `3d_baseline`、`3d_bs_predict`、`3d_gt_predict`。它们是 3D 策略的物品事件在符号环境中的回放，不能直接充当符号版 VMPO 分数。选择 `symbolic_baseline` 时，准备和复核步骤如下，已有下载文件可跳过第一条命令。

```powershell
Invoke-WebRequest -Uri https://storage.googleapis.com/dm-alchemy/agent_events.tar.gz -OutFile tmp/agent_events.tar.gz
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/checks.py --cache tmp/alchemy-cache --upstream --events-archive tmp/agent_events.tar.gz
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache reference --name symbolic_baseline --events-archive tmp/agent_events.tar.gz --output tmp/alchemy-runs/symbolic_baseline
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/run.py --cache tmp/alchemy-cache verify --input tmp/alchemy-runs/symbolic_baseline --events-archive tmp/agent_events.tar.gz
```

附加包 SHA-256 固定于 [assets.py](assets.py)，仅在内存中读取指定成员。表内 `symbolic_*` 名称均需该参数，其他参考档使用自带文件，须省略该参数。

## 离线核验记录

Windows x64、CPython 3.11.18。驱动 17 项与上游 213 项测试通过，0 跳过。每行覆盖全部 1,000 局，独立复核时每轮回报均一致。表中未调用模型。参考档条件各异，分数用于检查实现，不能作模型排名。

| 记录名 | 来源 | 平均每局回报 | 标准误 |
| --- | --- | ---: | ---: |
| `symbolic_baseline` | 上游符号基线存档 | 156.095 | 1.652 |
| `ideal_observer` | 理想观察者 | 284.417 | 1.593 |
| `search_oracle` | 已知规则的搜索 Oracle | 288.529 | 1.534 |
| `symbolic_predict_features` | 上游符号诊断存档 | 270.534 | 1.757 |
| `symbolic_predict_chemistry` | 上游符号诊断存档 | 155.727 | 1.660 |
| `symbolic_predict_chem_feat` | 上游符号诊断存档 | 264.532 | 1.889 |
| `symbolic_bs` | 上游符号诊断存档 | 256.386 | 1.967 |
| `symbolic_gt` | 上游符号诊断存档 | 280.351 | 1.622 |
| `baseline` | 3D 事件回放 | 155.182 | 1.630 |
| `belief_state_predict` | 3D 事件回放 | 265.815 | 1.796 |
| `ground_truth_predict` | 3D 事件回放 | 283.100 | 1.596 |
| `noop` | 本地接口检查 | 0.000 | 0.000 |

## 从零核对全部结果

```powershell
.\.venv-alchemy\Scripts\python.exe protocols/alchemy/full_check.py --cache tmp/alchemy-cache --events-archive tmp/agent_events.tar.gz --output tmp/alchemy-runs/full
```

[full_check.py](full_check.py) 串行运行驱动检查和 8 个上游非 3D 运行时测试模块，回放 11 份存档并运行 1 份空操作程序，再以整数动作重算所有逐轮回报。共 12 × 1,000 局，首次评价与独立复核各 2,400,000 步。最后将各份逐局结果的 SHA-256、均值和标准误与 [reference_checks.json](reference_checks.json) 做精确比对。若已完成这套流程，将 `--output` 改成 `--input` 并指定同一结果目录，可跳过首次生成，重新运行检查与独立复核。该模式也会核对当前 `noop.py` 的字节哈希，换行符改变后应重新生成该策略的记录。

本机在已有缓存下跑通了两条入口。全新生成并核验约 56 分钟，只复核已有结果约 27 分钟，均含 230 项测试。两次执行部分时间并行，时间只供安排机器使用，不能作为测试时限或模型用时预测。每 5 秒采样一次，此两条命令各自的进程树常驻内存之和最高分别约 4.4 和 4.8 GiB，包含上游测试开销。Windows x64 离线安装另验证了 24 个 wheel（合计约 68.4 MiB）、`pip check` 和全新缓存导入。下载、安装和首次编译用时另计。

## 能说明什么

[Wang 等论文表 1](https://datasets-benchmarks-proceedings.neurips.cc/paper_files/paper/2021/file/a3f390d88e4c41f2747bfa2f1b5f87db-Paper-round2.pdf#page=5) 报告 Symbolic VMPO 为 155.4 ± 1.6，理想观察者为 284.4 ± 1.6，Oracle 为 288.5 ± 1.5。理想观察者与 Oracle 的回放结果按论文精度一致。公开 `symbolic_baseline` 回放得 156.095 ± 1.652，不能复现表中第一项的精确数值。公开材料不足以确认它对应论文的哪次训练、检查点或重复，差异原因待核查。理想观察者按当前轮搜索，Oracle 可以知道真实规则。这两者是参考点，不构成同等信息条件下的排行榜。此处未重新训练任何模型。

[AlKhamissi 等，表 1](https://2022.automl.cc/wp-content/uploads/2022/07/how_to_learn_and_represent_abs.pdf#page=9) 在同一 1,000 局上比较过不同表示。A2C EPN 的原始表示得分为 158.91，修改输入、动作和记忆表示后为 272.85。动作映射本身就能影响结果，因此这里保留原始 40 动作，不合并重复药剂，不提供自动入锅。[RIME](https://cmu-aire.github.io/RIME/) 使用 20 个留出规则和 Oracle 归一化成绩，只作相关研究参考。

这份协议可以核实固定题库、原生交互和评分链路。它支持同一规则下连续十轮的适应性研究，单凭总回报无法区分先验知识、试探、局内记忆和搜索各自的贡献。正式模型提示、调用配额、额外计时、策略准入与隔离方案均待确认。单轮单测、人为拆分训练集、重组不同局做跨规则迁移、修改记忆权限或加入消融均不在本协议内。
