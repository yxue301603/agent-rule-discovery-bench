# COCO BBOB · 2023 实例集

在 CPU 上跑官方 `bbob` 全集，生成 COCO observer 数据、ERT 与 ECDF。这里复现两个官方 Python 示例的求解过程。它们的函数调用次数相差很大，只用来验收评测流程。没有运行模型、设置提示词或划分训练集。

## 评测单位和信息边界

| 项目 | 采用的官方设置 |
| --- | --- |
| 一题 | 最小化一个连续无约束黑箱函数。一题由函数、维度、实例三者指定。 |
| 全集 | 24 个函数 × 6 个维度（2、3、5、10、20、40）× 15 个实例（1–5、101–110），共 2,160 题。 |
| 版本 | 显式指定 `cocoex.Suite("bbob", "year: 2023", "")`。2.8.4 的空年份默认是 2018，对应 1–5、71–80，题数相同，实例不同。[上游套件定义](https://github.com/numbbo/coco-experiment/blob/5702f2137e1c988676efbe8869ace42fe21b0df9/src/suite_bbob.c#L34-L62) |
| 动作与反馈 | 输入一个实向量，获得一个目标值。每次求值记 1 FE。可知维度、目标数、约束数、初始解、兴趣区间、已有求值次数和最终目标命中标志。兴趣区间为每轴 [−5,5]，允许区间外求值。 |
| 保密项 | 所有题使用同一算法及设置，参数可以依赖维度。求解器不接收题号、实例号、题序、族标签、最优点、最优值或其他题的反馈。[官方实验规范](https://numbbo.github.io/coco-doc/experimental-setup/) |
| 评分 | 由 `cocoex.Observer("bbob", ...)` 和 `cocopp` 处理。按函数与维度聚合实例，各维度分别报告。保留官方多目标精度的 ECDF 图以及每组最终精度 Δf = 10⁻⁸ 的 ERT。未命中时 ERT 为 `inf`。[官方评测说明](https://numbbo.github.io/coco-doc/perf-assessment/) |

原版能检验统一求解策略是否适用于多类新实例。单靠成绩无法证明求解器发现了某个规律。跨题传递经验、公开同族关系、另外安排训练与测试、限定模型调用次数或时间、比较不同提示词，均需另行确认。这里没有启用这些设置。

## 两条官方示例

COCO 没有统一的每题 FE 上限，也没有统一墙钟时限。两个示例的 `budget_multiplier = 1` 都参与[是否重启的判断](https://github.com/numbbo/coco-experiment/blob/5702f2137e1c988676efbe8869ace42fe21b0df9/build/python/src/cocoex/utilities.py)。每组先完整扫过所有实例，再依据每实例平均 FE 是否已达到维度 D、成功次数和轮次上限决定是否重启。不会在求解器内部强制截断至 D 次。两个示例都会额外求值一次返回点，重复点也计费。

| 命令中的求解器 | 操作和停止规则 | 重启控制 |
| --- | --- | --- |
| `random-search` | 按[入门指南](https://coco-platform.org/getting-started/)的参数 `1` 运行[完整示例](https://github.com/numbbo/coco-experiment/blob/5702f2137e1c988676efbe8869ace42fe21b0df9/build/python/example/example_experiment_complete.py#L40-L128)。在兴趣区间内均匀抽 D 个点，返回最优样本。每题实际 D+1 次。 | 15 个实例对应最少 7 次成功的条件，最多 100 轮。首轮后预算条件即已满足。 |
| `nelder-mead` | [简版示例](https://github.com/numbbo/coco-experiment/blob/5702f2137e1c988676efbe8869ace42fe21b0df9/build/python/example/example_experiment_simple.py#L35-L60)使用 `repeater.initial_solution_proposal`。每组每 15 次中的首次从零点开始，其余按[官方三角分布](https://github.com/numbbo/coco-experiment/blob/5702f2137e1c988676efbe8869ace42fe21b0df9/build/python/src/cocoex/interface.pyx#L679-L725)生成。调用 `scipy.optimize.fmin(..., disp=False)`，保留该版 SciPy 默认收敛及函数调用、迭代停止条件。 | 按 `ExperimentRepeater(1)` 默认值，最少 11 次成功的条件，最多 20 轮。本次首轮后全部结束。 |

## 在仓库根目录运行

以下使用 Windows PowerShell 与 CPython 3.13.7 x64。其他系统将解释器路径换成虚拟环境内的 `bin/python`。只在独立虚拟环境安装 [固定版本](requirements.txt)，无需 GPU 或 Docker。

```powershell
python -m venv .venv-bbob
$py = ".venv-bbob/Scripts/python.exe"
& $py -m pip install -r protocols/bbob/requirements.txt
& $py -m pip check
& $py protocols/bbob/run.py inspect
& $py -m unittest discover -s protocols/bbob -p test_bbob.py -v
& $py protocols/bbob/run.py prepare --cache tmp/bbob-index
& $py protocols/bbob/reference.py fetch --sources tmp/bbob-source
```

首次安装和准备需要联网。`prepare` 只取 `cocopp` 导入时用到的八份[官方归档索引](https://github.com/numbbo/data-archive/tree/440fd72f07e90537b18b6f39866a906e0506dc70/data-archive)。可选的 `fetch` 取两个示例及其辅助文件。二者都按固定提交和 SHA-256 校验。以下步骤使用本地数据。每次采集和上游重跑都指定一个新目录。

```powershell
foreach ($solver in "random-search", "nelder-mead") {
    $out = "tmp/bbob-$solver"
    & $py protocols/bbob/run.py run --solver $solver --output $out --cache tmp/bbob-index --replay-rng "protocols/bbob/evidence/$solver.rng.json"
    if ($LASTEXITCODE) { throw "run failed" }
    & $py protocols/bbob/run.py audit --output $out --cache tmp/bbob-index
    if ($LASTEXITCODE) { throw "audit failed" }
    & $py protocols/bbob/reference.py check --sources tmp/bbob-source --output $out --work "tmp/bbob-reference-$solver"
    if ($LASTEXITCODE) { throw "reference check failed" }
}
```

省略 `--replay-rng` 时按示例使用 NumPy 当次初始随机状态，并保存为 `rng.json`。没有额外指定随机种子。跨平台或更换数值库后浮点结果可能变化。应以同机、同环境、同随机状态的上游逐字节比对为准。

也可以先用 `collect --solver random-search --output tmp/bbob-raw` 离线采集，用 `audit-raw --output tmp/bbob-raw` 校验，再用 `postprocess --output tmp/bbob-raw --cache tmp/bbob-index` 出图。以上子命令均接在 `run.py` 后。原始数据不完整时，应更换输出目录重新运行。仅后处理失败时，把 `exdata/`、`raw.json`、`rng.json` 和 `trials.csv` 原样复制到新目录，再对新目录执行 `postprocess`。

## 验收和结果

| 示例 | 题数 | 实际 FE | 命中最终精度的试次 | ERT 有限的组 | 上游原始文件逐字节一致 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 随机搜索 | 2,160 | 30,960 | 0 | 0 / 144 | 600 / 600 |
| Nelder–Mead | 2,160 | 4,804,557 | 277 | 31 / 144 | 600 / 600 |

[机器可读验收记录](evidence.json)包含重放用随机状态的路径、版本、原始数据摘要和 ERT 摘要。计时为每个求解过程及末次返回点求值的耗时之和，包含 observer 开销，未含制图、环境准备或上游重跑。计时只用于估算本地开销。命中次数为核对项，不用它替代 ERT 或 ECDF。

- `exdata/` 保留 24 个 `.info` 和 144 组各四个原始数据文件。`trials.csv` 逐试次记录函数、维度、实例、FE、命中标志与秒数。`raw.json` 记录版本、示例与校验摘要。
- `ppdata/index.html` 打开官方单算法报告。`ert.csv` 直接读取 `cocopp` 的最终精度 ERT。ERT 使用成功运行首次达标的 FE 和失败运行耗尽的 FE，按成功次数折算。ECDF 展示不同求值量下达到各精度目标的累计比例。此处只处理本地运行，省去简版示例末尾联网比较的 `bfgs!` 算法。
- `audit` 校验 `summary.json` 与文件摘要，重新读取 144 组数据，核对实例顺序、FE、目标命中、ERT 和图表文件。它用于发现缺失与意外改动，无法鉴别故意伪造的整套数据。
- `reference.py check` 从校验过的上游代码独立采集。只显式指定 2023 实例、恢复本次随机状态、跳过末尾后处理及其导入。排除上游额外的参数和终止备注文件后，逐字节比较 observer 数据。`parity.json` 位于 `--work` 指定的目录。报告目录名含时间，图表本身不参与上游逐字节比较。

## 接入已审核的本地求解器

使用 `run.py run --solver-file path/to/solver.py --output tmp/bbob-solver --cache tmp/bbob-index`。这沿用简版示例的起点、重启、末次求值及报告流程。文件提供 `fmin(fun, x0)`，返回一个有限实数向量。求解器自身须有停止逻辑。其停止规则、随机性与计算开销应在任何正式实验前单独核准。重放主进程随机状态无法控制求解器自行引入的随机性。

`fun(x)` 返回标量。可读字段为 `dimension`、`number_of_objectives`、`number_of_constraints`、`initial_solution`、`lower_bounds`、`upper_bounds`、`evaluations` 和 `final_target_hit`。每次试次另起解释器，临时目录独立，仅传递上述公开信息和起点。父进程记录源文件摘要。子进程按受信任本地代码运行，仍可能访问磁盘和网络。请勿直接运行未经审核的生成代码。此接口只做了通信、输入和依赖测试，表中的全套验收只覆盖内置的两个示例。
