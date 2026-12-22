# Agent 规律发现评测

**[从这里开始](transfer_v2/README.md)** · [协议定稿](transfer_v2/PROTOCOL.md) · [17 页 PDF](transfer_v2/PROTOCOL.pdf) · [七项决定](transfer_v2/DECISIONS.md) · [安装与复现](transfer_v2/SETUP.md) · [十项核查结果](transfer_v2/VERIFICATION.md)

**研究问题**　Agent 能否从有限反馈中发现可检验的规律，并在新题上据此改变选择、提高成绩？主比较 H 对 P 让两个新会话获得同一份操作经验，只有 H 额外得到训练者提出的规律。另设 A 独立解题和 R 仅拿规律两个条件。

**[十项任务的交接规则](transfer_v2/HANDOFF.md)**　每条规律都有训练者自己写的说明。附件按目标分为结构估计、系统响应预测、候选性能预测、共同历史重拟合四类。

**首轮范围**　v2 于 2026 年 12 月 22 日定稿。十项任务、三套 CLI、各三次独立重复，共 90 个配对单元。每个单元共享一次训练，每个 Fit 交互起点一份预算，训练者可申请 0–2 次完整 Dev 验证。A、P、R、H 分别交一份冻结程序。十项全部执行时最多生成 360 份程序。

**当前状态**　已核对离线准备、合成交接与参考程序。公开工具不包含模型服务凭据或正式运行入口。尚未启动本轮模型实验或正式 Test。下方旧成绩适用各自的历史协议。

从仓库根目录运行，前三条只需 Python 3.11 及以上的标准库。第四条列出带数据复核的命令，默认不会执行。

```bash
python3 -B -m transfer_v2 check
python3 -B -m unittest discover -s transfer_v2 -t .
python3 -B -m transfer_v2 rehearse
python3 -B -m transfer_v2.suite --out ../reference-check
```

整个仓库供评测端使用，含留出索引和历史答案。请仅向参测端交付当前阶段允许看到的输入。

## 前一版评审资料

[先前的换机指南](transfer_review/README.md) · [原始划分依据](transfer_review/protocol.md) · [核查证据与小实验](transfer_review/verification.md) · [Mac 测前工具](preflight/README.md)

保留上一版的依赖、数据索引和核查记录。下列命令复核上一版的内容。

```bash
python -B -m transfer_review check
python -B -m unittest discover -s transfer_review -t .
python -B -m transfer_review rehearse
```

查看 [上一版离线核对表](transfer_review/review.html) 请先下载仓库再用浏览器打开。

## 归档的 A/C 方案

[此前的十项任务与 A/C 两组对照](transfer/README.md)

A 独立解题。C 在 Fit 上探索，按需提交 Dev，根据反馈修正假设，只把一份文字摘要传给新会话。两组锁定程序后，在相同 Test 起点和预算下配对评分。共 207 对、414 份正式程序，均为计划数。

- [十项任务、划分与预算依据](transfer/tasks.md) · [会话正文](transfer/prompts.md) · [任务清单](transfer/jobs.csv) · [经验传递与相关工作](transfer/README.md#经验怎样传到新题)
- 从仓库根目录运行 `python -B -m transfer.protocol check`，再运行 `python -B -m unittest discover -s transfer -t .`。使用 Python 3.11 及以上，无需密钥。
- 当前提供离线流程和接口复核。训练资源与停止规则待定。下方历史成绩不能当作两组实验结果。

## 历史复验与原版运行入口

**[原版评测协议与运行入口](protocols/README.md)** 包含六条路线、两个同论文备选入口、上游版本、分任务运行与核验命令。下文记录历史留出复验，二者的任务范围和评分口径分别保留。

本仓库保存 2026-11-30 留出复验的冻结协议、原生 CLI 策略、逐步轨迹和成绩。Claude Code、Codex、DSH 各自在纯做题、通用提示、定向提示下独立生成三份策略。每份策略在同一任务的三个实例上运行。定向策略另做同代码反馈消融。

## 查结果

- [逐局结果](discovery_bench/replication_20261130/episodes.csv) 包含 729 个主测位置和 243 个反馈消融位置。按主协议统计时排除 `recovery=True` 的成绩；空成绩表示没有合法终点。
- [原生分数](discovery_bench/replication_20261130/native_scores.csv) 按任务、CLI、提示和实例列出有效数和中位数。[配对对照](discovery_bench/replication_20261130/comparisons.csv) 单列胜负、缺失和收益。[源码消融](discovery_bench/replication_20261130/source_pairs.csv) 比较完整代码与预先指定的修改。
- [冻结协议](discovery_bench/replication_20261130/protocol.json) 给出完整提示、模型、预算和判据。[Gset 修订](discovery_bench/replication_20261130/gset_amendment.json) 指定进入主结果的三个诱导子图。存档的父图轨迹仅供检查。
- [复验报告](discovery_bench/replication_20261130/九项冻结名单与新实例复现.md) 含九项结果与局限。不同任务保留各自的原生单位。

## 离线复算成绩

从仓库根目录进入 `discovery_bench`。以下命令使用 Python 3.11+ 标准库，从存档策略与轨迹重新生成统计表，不调用模型。

```powershell
cd discovery_bench
$env:FORMAL_PANEL = 'replication-final'
python formal_five.py freeze
python formal_results.py
python replication_evidence.py
python formal_pairing.py
python replication_report.py
```

Linux 使用 `export FORMAL_PANEL=replication-final`。每个 `runs/<任务>/<CLI>/<提示>/<重复>/` 目录保存策略与逐步观测。发布包保留生成时长与失败标记，省略网关回执与生成失败日志。模型随机性和系统负载会影响重新采样及限时策略的结果。

## 重跑环境或另行采样

1. Windows 本轮使用 Python 3.13。在独立虚拟环境安装 `python -m pip install -r requirements.txt`。BBOB、WFG、IOH 与已附诱导图的 Gset 可以直接评分。
2. 宏布局先运行 `python ../bbob-api/ext_agentic.py --prepare` 和 `python replication_assets.py`。LCBench 运行 `python prepare_lcbench.py`。MovieLens 从 [GroupLens](https://files.grouplens.org/datasets/movielens/ml-100k.zip) 下载原始压缩包，放到仓库根目录的 `tmp/ml-100k-selection.zip`。各适配器会校验文件。
3. CompilerGym、BOPTEST 使用 Ubuntu 22.04 x86-64、Python 3.10。独立环境安装 `numpy==1.26.4 mini-racer==0.14.1 llvmlite==0.41.1 fmpy==0.3.20`，从 `discovery_bench` 运行 `python prepare_seven_linux.py`。设置 `LD_LIBRARY_PATH="$PWD/assets/compat/lib/x86_64-linux-gnu:$PWD/assets/compat/usr/lib/x86_64-linux-gnu"` 并导出，再在此环境评分。
4. 安装相应原生 CLI，使 `claude`、`codex`、`dsh` 位于 PATH，或用 `DISCOVERY_DSH_CLI` 指定 DSH。生成策略时，设置环境变量 `DISCOVERY_API_KEY` 为实验适配器所用 DMX 网关的凭据。离线评分无需密钥。

以下命令在单独目录用 BBOB 的一组演示生成和评分。从 `discovery_bench` 运行，其他组合可通过 `--tasks`、`--models`、`--arms` 和 `--draws` 选择。评分器默认复用已落盘的轨迹。要核对已有记录的动作与终点，使用 `audit`。

```powershell
$env:FORMAL_PANEL = 'replication-final'
$env:FORMAL_REPLICATION_OUT = Join-Path (Get-Location) '../scratch/fresh'
New-Item -ItemType Directory -Force $env:FORMAL_REPLICATION_OUT | Out-Null
Copy-Item replication_20261130/gset_amendment.json $env:FORMAL_REPLICATION_OUT
Copy-Item replication_20261130/graphs $env:FORMAL_REPLICATION_OUT -Recurse
python formal_five.py freeze
python formal_five.py generate --tasks bbob --models codex --arms targeted --draws 1
python formal_five.py evaluate --tasks bbob --models codex --arms targeted --draws 1
python formal_five.py audit --tasks bbob --models codex --arms targeted --draws 1
```
