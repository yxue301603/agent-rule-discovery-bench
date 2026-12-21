# 在目标机器上准备和复核

先读 [协议](protocol.md) 和 [核查结果](verification.md)。以下命令只准备原始任务输入或运行宿主侧参考核查。没有模型执行入口，不需要 CLI 凭据、GPU 或后台服务。BOPTEST 这里只复核配置和已归档 KPI，重新跑楼宇仿真有独立的 Linux 依赖。

## 1. 拷贝并检查

使用交付的 ZIP，解压并进入包含 `transfer_review`、`transfer`、`protocols` 三个目录的根目录。也可以取得完整仓库。

```bash
git clone https://github.com/yxue301603/agent-rule-discovery-bench.git
cd agent-rule-discovery-bench
python -B -m transfer_review check
python -B -m unittest discover -s transfer_review -t .
python -B -m transfer_review rehearse
```

如果命令名为 `python3`，请替换 `python`。以上只用标准库。归档索引是输入的一部分，不在目标机器重新随机抽题。旧版生成脚本依赖早期目录布局，调用新版无需重建它们。

## 2. 按需建环境

示例把虚拟环境、缓存、结果放在源码目录外。路径均可替换。每个环境只需装一次。下列安装版本对应本次核查的 CPython 环境。未在所有系统上验证可用 wheel。Windows 可用 `py -3.13` 和 `py -3.11`，安装时无需激活环境。只运行一个任务时只建对应环境。

| 环境 | 适用范围 | 依赖 |
| --- | --- | --- |
| tools | 宏布局小型直连复核、IOH/PBO、M4、ASlib，以及 NAB、MovieLens、楼宇归档 | [工具依赖](requirements-tools.txt)，以 CPython 3.13.7 为准。后三项可单独使用标准库 |
| bbob | COCO 数值例程和限额复算 | [BBOB 锁](../protocols/bbob/requirements.txt)，CPython 3.13.7 |
| hpob | HPO-B 完整元表、归一化及初始化核查 | [HPO-B 锁](../protocols/hpob/requirements.txt)，CPython 3.13.7 |
| alchemy | Symbolic Alchemy 规则与动作回放 | [Alchemy 锁](../protocols/alchemy/requirements.txt)，CPython 3.11，需独立环境 |

**Windows PowerShell**

```powershell
py -3.13 -m venv ../bench-env/tools
py -3.13 -m venv ../bench-env/bbob
py -3.13 -m venv ../bench-env/hpob
py -3.11 -m venv ../bench-env/alchemy
../bench-env/tools/Scripts/python.exe -m pip install -r transfer_review/requirements-tools.txt
../bench-env/bbob/Scripts/python.exe -m pip install -r protocols/bbob/requirements.txt
../bench-env/hpob/Scripts/python.exe -m pip install -r protocols/hpob/requirements.txt
../bench-env/alchemy/Scripts/python.exe -m pip install --only-binary=:all: -r protocols/alchemy/requirements.txt
```

**Linux 或 macOS**

```bash
python3.13 -m venv ../bench-env/tools
python3.13 -m venv ../bench-env/bbob
python3.13 -m venv ../bench-env/hpob
python3.11 -m venv ../bench-env/alchemy
../bench-env/tools/bin/python -m pip install -r transfer_review/requirements-tools.txt
../bench-env/bbob/bin/python -m pip install -r protocols/bbob/requirements.txt
../bench-env/hpob/bin/python -m pip install -r protocols/hpob/requirements.txt
../bench-env/alchemy/bin/python -m pip install --only-binary=:all: -r protocols/alchemy/requirements.txt
```

建议在各环境执行 `-m pip check`。若某个包不支持目标系统，保留失败记录，优先换到有对应 wheel 的解释器和平台，不静默更改上游版本。完整的 AgenticBBO 论文环境另按[原始安装与 uv 锁](../protocols/agentic_bbo/README.md)处理。本包 tools 环境只加载已核验的原始随机算法、修复和评分代码，不能宣称安装了整个 AgenticBBO 依赖树。

## 3. 准备数据

`prepare` 默认为离线校验。加 `--fetch` 才尝试获取缺失的源文件。它还可能在缓存中解压源码、构建 Alchemy 的 protobuf 绑定。不要把缓存放到公开的仓库或 Agent 工作目录。可以只保留 `--tasks` 后需要的任务。以下命令使用 POSIX 解释器路径，Windows 把每行的 `bin/python` 换为 `Scripts/python.exe` 即可。

```bash
../bench-env/tools/bin/python -B -m transfer_review.prepare --cache ../bench-cache --tasks macro pbo nab aslib movielens m4 boptest --fetch
../bench-env/bbob/bin/python -B -m transfer_review.prepare --cache ../bench-cache --tasks bbob
../bench-env/hpob/bin/python -B -m transfer_review.prepare --cache ../bench-cache --tasks hpob --fetch
../bench-env/alchemy/bin/python -B -m transfer_review.prepare --cache ../bench-cache --tasks alchemy --fetch
```

重复执行时去掉 `--fetch` 即可验证现有缓存。只要一项失败，命令会以非零状态退出，并打印缺失的任务。不要从不同版本的文件中拼接出通过校验的假记录。若迁移已有文件，按下表放到缓存根目录下。

| 目录 | 所需文件与处理 | 固定来源 |
| --- | --- | --- |
| macro | `agentic.zip` 或已解压的 `upstream/bbo` 及同级 `pyproject.toml`、`uv.lock`。目录树按 LF 校验 | [AgenticBBO a93ba3f](https://github.com/lamda-bbo/agentic-bbo/tree/a93ba3fc1b53246a81646552f1af54881c349493) |
| bbob | 无需额外数据目录。发布包自带例程起点随机状态和首次命中指纹。它们仅用于此次兼容性核查 | [COCO](https://numbbo.github.io/coco-doc/experimental-setup/) |
| alchemy | `dm_alchemy.zip` 或完整的 `cache/dm_alchemy-版本号`，以及 `agent_events.tar.gz` | [固定源代码](https://github.com/google-deepmind/dm_alchemy/tree/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0)与[参考事件](https://storage.googleapis.com/dm-alchemy/agent_events.tar.gz) |
| hpob | `hpob_handler.py`、`methods/random_search.py`、`bo-initializations.json`、三份 `meta-*-dataset.json`。保留 methods 子目录 | [代码](https://github.com/machinelearningnuremberg/HPO-B/tree/f16c0c52c27ba4e928dd3ad648231726cb06a9ab)及[完整数据](https://huggingface.co/datasets/Sebastianpinar/hpob/tree/6b7a3fe1798b8058878f915e292a617be40f849b) |
| pbo | 安装 `ioh==0.4.2`。无需下载题目 | [IOH v0.4.2](https://github.com/IOHprofiler/IOHexperimenter/tree/v0.4.2) |
| boptest | 原版目录，含 `baselines` 和 `testcases`。归档检查不需要原机器的日志 | [BOPTEST v0.9.0](https://github.com/ibpsa/project1-boptest/tree/v0.9.0)与[文件锁](../protocols/boptest/upstream.json) |
| nab | `nabsrc.zip`。校验使用到的 122 个成员和原生评分器，允许压缩包根目录名不同 | [NAB ea702d7](https://github.com/numenta/NAB/tree/ea702d75cc2258d9d7dd35ca8e5e2539d71f3140) |
| aslib | 5 个 ARFF 和 `description.txt`，本地文件名统一加 `SAT12-INDU_` 前缀 | [ASlib 551b22b](https://github.com/coseal/aslib_data/tree/551b22beef8df17de59286b4822ef720e0aa4d6f/SAT12-INDU) |
| movielens | 原包保存为 `ml-100k-selection.zip`，无需解压 | [GroupLens ML-100K](https://files.grouplens.org/datasets/movielens/ml-100k/) |
| m4 | 六份 `频率Train.csv`，例如 `YearlyTrain.csv`，以及 `submission-Naive2.csv`。程序自动改名并尝试读 RAR。未使用官方 Test 目标 CSV | [M4 6c1067e](https://github.com/Mcompetitions/M4-methods/tree/6c1067e5a57161249b17289a565178dc7a3fb3ca) |

M4 若缺少 RAR 读取能力，用支持该格式的 7-Zip 或 unrar 解出 `submission-Naive2.csv` 放在 RAR 旁边，保留原始字节。再次执行离线检查。HPO-B 会加载完整元数据，内存不足时单独执行。BOPTEST 如需实际重新仿真，另见 [Linux、PyFMI 与原版 FMU 说明](../protocols/boptest/README.md)。

## 4. 运行参考核查

只在相应环境准备完成后执行。下面会读取宿主级别的参考数据，不能从参测者会话启动。每个命令只使用启动它的解释器，不会在环境之间自动切换。多个任务在各自子进程中串行核查。不会访问模型服务。

```bash
../bench-env/tools/bin/python -X utf8 -B -m transfer_review.run_checks --cache ../bench-cache --tasks macro pbo nab aslib movielens m4 boptest --out ../bench-results/tools
../bench-env/bbob/bin/python -X utf8 -B -m transfer_review.run_checks --cache ../bench-cache --tasks bbob --out ../bench-results/bbob
../bench-env/hpob/bin/python -X utf8 -B -m transfer_review.run_checks --cache ../bench-cache --tasks hpob --out ../bench-results/hpob
../bench-env/alchemy/bin/python -X utf8 -B -m transfer_review.run_checks --cache ../bench-cache --tasks alchemy --out ../bench-results/alchemy
```

产物为每任务一个 JSON，ASlib 和 MovieLens 共用 `folds.json`。若分开运行这两项，请用不同的输出目录。重跑请提供新的输出路径。缺少输入、校验不符或目标已存在时会报错，已完成文件保留。宿主核查的数据与本次结果可对照 [核查记录](verification.md) 和 [证据文件](evidence)。容器压缩字节、浮点差异等需按来源排查，不自动放宽标准。

## 5. 交给负责接入的人

- [prompts.py](prompts.py) 从同一份 Markdown 读取模板。提供完整且已批准的精确字段才可渲染。正式共同正文只生成一次。额外提示不通过自由文本参数拼接。
- [review.py](review.py) 的 `TrainingLog` 在训练前固定允许的反馈字段，记录初始主张、Fit 证据、候选字节、事前预测和回执。冻结只能选已登记版本，不能用后来的材料或证据替换它。当前演练的是串行提交的可导出材料路径。
- `packet` 从已冻结且经宿主登记的材料构造单一视图。A 不接收训练快照。H、R、P 逐一核对内容和依赖。`compare` 报告输入有无差异，不声称已经发现或使用规律。
- `Readiness` 覆盖共享训练快照的候选对照。所有条件先登记策略和共同权限。NAB 需要与本条件对应的完整 Dev 预测向量，按原顺序重新校准。条件缺失时不出齐备回执。宿主仍需核对预测来源。
- 宿主需要在受控环境另接 CLI、原生执行器、资源计数和评分日志。上面这些接口不会启动正式评测。流程回归例子见 [test_review.py](test_review.py)。
