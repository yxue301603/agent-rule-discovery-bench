# AgenticBBO 论文主面板 · 三个任务族

[论文](https://arxiv.org/pdf/2610.12183)的主实验有五个领域共 77 题。这里跑其中三个完整任务族的数值基线并准备原生 Agent 上下文。数据库调优和分子设计未运行。不能从这三个任务族推算五域总分。CL-Bench 的数据库探索与 DBTune 测的是不同能力。

| 入口 | 目标与反馈 | 题 × 原生种子 | 冻结历史 ＋ 新增 | 一套新增 |
| --- | --- | ---: | ---: | ---: |
| macro | BBOPlace，移动 32 个宏的二维位置，原版修复后给 HPWL，越低越好 | 12 × 2 | 50 ＋ 200 | 4,800 |
| ab-bbob | BBOB，10 维连续函数，返回函数值 | 24 × 2 | 20 ＋ 100 | 4,800 |
| ab-hpo | Bayesmark，给学习器配置。分类最小化 1 减交叉验证准确率，Diabetes 回归最小化均方误差 | 25 × 2 | 5 ＋ 25 | 1,250 |

每条 HPO 轨迹结束时，另在保留集对历史最优配置评估一次。共 50 次，结果不反馈给求解器，不进入 25 个新增搜索步的过程分。

[锁定版本](https://github.com/lamda-bbo/agentic-bbo/tree/a93ba3fc1b53246a81646552f1af54881c349493)中，[主清单](https://github.com/lamda-bbo/agentic-bbo/blob/a93ba3fc1b53246a81646552f1af54881c349493/bbo/experiments/assets/main.json)含 2、3、4、5 四个种子，[主面板 GP 参照](https://github.com/lamda-bbo/agentic-bbo/blob/a93ba3fc1b53246a81646552f1af54881c349493/bbo/experiments/assets/anchor_inventory.csv)对应 2、3。驱动逐题连接合同、初始点和参照，拒绝漏配或重复。论文诊断小组、无主面板参照的另两个种子与主面板不混用。相同电路换起点不能检验换电路迁移。ab-bbob 和 ab-hpo 也不能替代 COCO 全套或 HPO-B v3。

## 准备

在仓库根目录使用 Linux、Python 3.11、uv 和 unzip。测试用 Ubuntu 22.04、uv 0.11.15。Windows 可检查文件，实际运行需 POSIX 接口。使用独立的源码目录，避免 Git 自动更改换行。以下准备命令会下载官方文件。

```bash
set -e
mkdir -p tmp
REV=a93ba3fc1b53246a81646552f1af54881c349493
UP="$PWD/tmp/agentic-bbo-$REV"
curl -fL "https://codeload.github.com/lamda-bbo/agentic-bbo/zip/$REV" -o tmp/agentic.zip
echo "a89ce87552fd25a20ba9ce571052038659edd1e00e8ec063d42a1e02bd7e4481  tmp/agentic.zip" | sha256sum -c -
unzip -q tmp/agentic.zip -d tmp
export PYTHONUTF8=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
(cd "$UP" && uv sync --frozen --python 3.11 --extra dev --extra hpo --no-editable)
PY="$UP/.venv/bin/python"
(cd "$UP" && "$PY" -m bbo.experiments.verify_assets)
```

若需要 Sobol，另行安装 PyTorch。此版本仅装 `hpo` 仍缺少 `torch.quasirandom.SobolEngine`。使用与锁文件主版本一致的 CPU 构建，避免 GPU 依赖。再次执行 `uv sync` 可能清掉额外安装的包。

```bash
uv pip install --python "$PY" 'https://download-r2.pytorch.org/whl/cpu/torch-2.11.0%2Bcpu-cp311-cp311-manylinux_2_28_x86_64.whl#sha256=8a56a8c95531ef0e454510ba8bbd9d11dc7a9000337265210b10f6bfeacdd485'
```

## 复现

沿用同一终端中的 `PY` 和 `UP`。替换 `F` 为另两个入口即可复现各自全套。`ALG` 可以取 `random` 或 `sobol`。测试中随机基线从同一锁文件的离线 wheel 环境运行，Sobol 另装 CPU 包。输出目录在上游源码外，首次必须不存在。

```bash
F=macro
ALG=random
OUT="tmp/$F-$ALG"
"$PY" -m protocols execute "$F" check --upstream "$UP"
# 同一任务族仅需首次执行这一行。切换数值算法时跳过已有的上下文检查。
"$PY" -m protocols execute "$F" audit-agent --upstream "$UP" --output "tmp/$F-$ALG-context"
"$PY" -m protocols execute "$F" run --upstream "$UP" --algorithm "$ALG" --output "$OUT"
"$PY" -m protocols execute "$F" verify --upstream "$UP" --algorithm "$ALG" --output "$OUT"
"$PY" protocols/agentic_bbo/crosscheck.py --upstream "$UP" --output "$OUT"
```

- `check` 固定源码树、依赖清单和全部逐题参照。`audit-agent` 可单独进行一次，调用原生 `--algorithm agentic --tools T0 --dry-run`，确认首次提示文件非空，核对六个读写工具、初始化、持久会话和运行时声明。模型调用和新目标评价须均为零。该步骤使用上游模拟引擎，不启动真实 Docker 或模型。它不能证明模型可用。
- `run` 通过原生 `bbo.run` 完成独立的数值算法轨迹。宏布局在本机回环地址临时启动上游 BBOPlace 服务，结束即关闭。若部分**完整**轨迹已存在，可加 `--resume`，脚本先验证每份已有记录。单条轨迹中断时保留原目录，换新目录重跑，避免混合不同运行的观测。
- `verify` 逐条核对设置、初始样本、编号、成功状态、请求配置、返回值、原版摘要与总表。`crosscheck.py` 再逐案调用上游 `bbo.experiments.report` 复核所有评分字段。这只能验证可信环境中记录的一致性，无法据此防止同时篡改全部文件。
- [上游计分](https://github.com/lamda-bbo/agentic-bbo/blob/a93ba3fc1b53246a81646552f1af54881c349493/docs/scoring.md)按新增步骤的历史最优值逐点归一化。用配对 GP 参照、适用的理论界或初始化尺度。若 GP 没有改善，保留原版处理分支。综合分为过程均值的 70% 加末步的 30%，先在题内平均两颗种子，再在族内等权平均题目，越高越好。仅验收完整轨迹，拒绝静默补齐。

## 信息边界

同一条轨迹内可根据公开问题、初始历史及后续反馈提出假设并尝试新配置。禁止读取隐藏模拟器、网表、权重和参照文件。不同题与不同种子间清空状态。上游 T0 按需读上下文，保留题内会话，不限原生工具次数，审计输出的回合超时为 null。其孤立 Docker 配置声明 32 CPU 和 4 GiB 内存。本机 CPU 数值复现与上下文核验没有宣称完成该容器内的在线 Agent 实验，也未将工具次数或运行分钟数折作目标评价次数。
