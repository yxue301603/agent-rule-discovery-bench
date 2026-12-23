# 安装与离线复现（v2 归档）

> 此页保留旧版设定，供查阅历史方法。请以[现行评测协议](../PROTOCOL.md)和 [BBOB 单元表](../BBOB_UNITS.csv) 为准。

在仓库根目录操作。只做结构检查时可以直接使用 Python 3.11 及以上的标准库。完整参考运行使用 Apple Silicon Mac、Linux 容器及本地 CPU，未用 GPU。所需数据和镜像没有打进 Git 仓库。

## 1　验证源码

```bash
python3 -B -S -m transfer_review check
python3 -B -S -m transfer_v2 check
python3 -B -S -m unittest discover -s transfer_v2 -t .
python3 -B -S -m transfer_v2 rehearse
python3 -B -S -m transfer_v2.suite --out ../reference-check
```

最后一条打印 23 步命令，含被调用的解释器路径，没有执行副作用。若只需查看协议或核对实验规模，到这里即可。目录职责如下。

| 目录 | 用途 |
|---|---|
| 仓库内的 `transfer_v2/` | 首轮定稿、交接、汇总、回放与回读 |
| [preflight/locks/](../preflight/locks/) | 解释器、客户端依赖与仿真镜像的版本清单 |
| [原始索引](../transfer/index/)、[核查程序](../transfer_review/checks/)、[任务适配器](../protocols/) | 实例划分、参考数据检查与原生任务接口 |
| 仓库同级的 `bench-env/`、`bench-cache/` | 解释器、上游输入、依赖和镜像的构建材料 |
| 示例输出 `../reference-check/` | 评测端专用的题面、表格、日志和回执。可换成新目录 |

## 2　安装并核对依赖

完整安装脚本面向 Apple Silicon。需要 Git、Apple Command Line Tools 中的 clang++、uv、Node.js 和 npm、libomp、7zz 或兼容的 RAR 解压工具，以及支持 Linux arm64 与 amd64 的 Docker。后者用于原建筑仿真。核对环境无需调用模型。

```bash
export PATH="$PWD/../bench-env/bin:$PATH"
python3 -B -m preflight.bootstrap --install-missing --images
P=../bench-env/tools/bin/python
"$P" -B -m transfer_v2.pbo_source --refs ../bench-cache/refs --fetch
```

- 上面两条安装命令需要网络，下载数 GB 公开资料和依赖。安装时会缓存原任务的完整归档，包括评测端留出数据。安装和验收不会给参测程序这些归档。
- [锁定清单](../preflight/locks/)固定六套项目解释器、三套 Linux 依赖、两份 CLI 依赖树和六个 Docker 镜像。已用的 Python 版本为 3.13.7 和 3.11.18。两个版本对应不同任务，不能共用一个虚拟环境。构建镜像的摘要若与锁定记录不同，还要复核该构建的实际运行结果。
- IOH/PBO 单独核对 [2019 年 12 月的源码](https://github.com/IOHprofiler/IOHexperimenter/tree/45baf39da1ebd620d1a0607c4ef01d24e5e34673) 及 99 个原始文件。已有同一提交的 codeload 压缩包时，可把 `--fetch` 换作 `--zip /path/to/archive.zip`。已有完整目录时直接去掉 `--fetch`。
- 已安装好时只运行下面两条核验命令，缺依赖时会指出问题。6 个镜像都应在本地。预装的旧目录不会被当成可覆盖的临时目录。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m preflight.bootstrap --images
"$P" -B -m transfer_v2.pbo_source --refs ../bench-cache/refs
```

## 3　选取核查范围

**轻量检查**。下面会检查题面、导出定稿材料并在临时目录演练文件可见性。运行完查看 `v2-kit/host-tables/工作量.csv` 和 `配对登记.csv`。完整题面在 `v2-kit/host-prompts/<任务>/` 下。严禁将整个目录直接交给某组。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m transfer_v2.suite --out ../kit-check --only tests kit rehearse --run
```

**完整离线参考复现**。请选择一个新的输出目录。会逐一启动多个本地容器，通常需要数小时。十项实际覆盖范围见[逐项记录](VERIFICATION.md)。全套都使用已审查的固定程序，模拟客户端没有外网连接。正式模型调用、留出集打分、真实研究结果都不在此步骤内。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m transfer_v2.suite --out ../reference-check --run
```

**单独重做某些环节**。用 `--only` 选择已经列出的步骤名称。执行顺序固定，依赖需要事先准备。一个步骤失败会停止本次命令。原始资料和已有回执会保留。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m transfer_v2.suite --out ../two-check --only macro bbob priority --run
"$P" -B -m transfer_v2.suite --out ../transport-check --only transport --run
```

| 步骤名 | 输入和检查内容 |
|---|---|
| `environment`、`sources`、`tests` | 环境、历史源码和纯标准库测试 |
| `kit`、`rehearse`、`transport` | 全量题面和表格、合成交接、三个命令行客户端与本地模拟服务 |
| `macro`、`bbob` | 先在干净进程跑 Fit，预登记版本与预测，再在另一个进程跑 Dev。可在单步骤命令中显式传入已核对的 `--fit` 目录 |
| `priority` | 读取上述两项的 Fit 与 Dev 记录，抽取两种种子及六个维度，隔离回放四组 |
| `alchemy` | 通过 Linux arm64 的原始环境与隔离回调验证动作序列 |
| `pbo`、`pbo-wire`、`pbo-fast` | 2019 源码编译、标准回调和单独的二进制通信检查 |
| `hpob-direct`、`hpob-worker` | 直接回调与隔离回调使用相同的公开示例策略。需同时完成才能交叉核对 |
| `bop-wire`、`bop-bestest_air`、`bop-singlezone_commercial_hydronic` | 一个真实 Fit 控制回调以及两个 Dev 楼宇的原装控制器。默认每楼一个进程，控制耗时受并行度影响 |
| `nab`、`aslib`、`movielens`、`m4` | 流式检测与阈值、代价和超时、批量预测与时间窗口 |
| `verify` | 完整回读，结果在 `v2-verified.json` 中 |

宏布局及 BBOB 默认都在各自的 `v2-ref-任务/` 下生成 `fit/` 和 `dev/`。沿用历史 Fit 记录时，应将记录放在同一结果根目录下的 `separate-任务-fit/`。如果还有历史 `separate-任务-dev/`，脚本会额外比较逐题表，BBOB 还会比较目标表。无历史表时 `matched_previous` 为 `false`，仍校验本次的完整记录。

BOPTEST 某楼中断后，可以先核对已有行，再在该楼的单独命令后加 `--resume` 仅补缺失项。此选项不改变查询规则。其他输出写到新路径，避免和既有运行混淆。

## 4　复核完成的记录

在已有完整输出目录上重复读取。去掉 `--out` 直接打印结果。该命令不启动 Docker、模型、优化器或仿真器。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m transfer_v2 verify-local --cache ../bench-cache --results ../reference-check
```

回读时重新生成题面和表格，复算宏布局、COCO 日志与 PBO 的固定 F1 通信，逐份核对客户端回执、控制器和其他任务的汇总。如果结果目录中有独立的 `movie-order.json` 和 `m4-compare.json`，还会额外比对原始顺序及 R 参照。摘要校验无法替代对所有数值计算的独立重做。

原有项目和上游宏布局的回归测试可另行运行，输出需指定新目录。

```bash
"$P" -B -m preflight.regression --upstream --out ../preflight-regression
```

其中一项上游测试会临时监听本机回环地址 `127.0.0.1`。若执行环境禁止绑定该地址，该测试会在启动本地服务时失败。无需外部模型账号。

## 5　单独核对三套客户端读取附件

这一项独立于常规 23 步。使用已安装的 Linux CLI、锁定的 Node 镜像和 12 个独立的断网容器。首条命令需要新目录，第二条只回读已有回执。

```bash
P=../bench-env/tools/bin/python
"$P" -B -S -m transfer_v2.file_probe --cache ../bench-cache --out ../attachment-check
"$P" -B -S -m transfer_v2.file_probe --verify --out ../attachment-check
```

模拟服务按固定顺序请求 `prompt.txt`、`materials/entry_1`、`materials/entry_2`。三条路径都只用于合成样例。每个文件的回传结果必须对应原调用。读不到的文件只有在原目录确实缺失且工具明确报告缺失时才通过。容器没有挂载本机账户、项目目录或题库。

预期回传内容 24 次，另 12 次符合预期缺失。查看[文件检查摘要](file_probe.json)和[结果解释](VERIFICATION.md#三套客户端实际能读到哪些文件)。这个调用顺序不用于正式题面。

## 6　检查交接的预测代码能否运行

使用固定的合成预测模块，检查十项任务各四组。首条命令只打包并编译包装程序。第二条使用已准备好的本地镜像，换两份合成历史，各自启动全新断网进程。输出路径须未被占用。

```bash
P=../bench-env/tools/bin/python
"$P" -B -S -m transfer_v2.handoff_probe --out ../package-check.json
"$P" -B -S -m transfer_v2.handoff_probe --run --out ../handoff-probe.json
```

第二条命令应得到 80 个容器回执。A、P 没有规律输出。R 和 H 在同一历史给出相同估计，换历史后重新计算。合成例子只使用 Python 标准库。真实附件仍需检查依赖、所需输入和返回语义。该检查独立于常规 23 步和客户端文件读取。

## 7　隔离范围

新程序只读获准的题面和材料。评测端保管源归档、真实实例编号、初始随机状态、诊断日志、Dev 明细、阈值和任何留出答案。命令行客户端使用受控的本地回包，不加载真实账号。Docker 进程隔离供审查过的参考程序使用，尚未验证任意不可信代码的安全执行。历史脚本中另有真实调用入口，本流程不使用它们。
