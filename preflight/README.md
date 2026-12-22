# 新 Mac 上的测前准备

这个目录可用来核对十项任务的上游输入、生成 Fit 材料、回放已有参考结果、检查三个 CLI 的分阶段交接。所有示例都只做准备。没有正式模型、外折、反馈额度、试验条件或付费许可。**请勿把整个代码目录、缓存或外折父目录给参测程序。** 旧版存档含参考值和 Test 信息。

## 在已经准备好的机器上

以下命令从代码仓库根目录执行。需要同级的 `bench-env`、`bench-cache`、`bench-results`。主核对命令只读取已保存的输入与记录，不执行策略，不需要 Docker、网络或密钥。缺少记录会报错，不会帮你启动实验。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m preflight
"$P" -B -m preflight.projections --out ../bench-results/materials --verify
"$P" -B -m preflight.cycle macro --out ../bench-results/cycle-macro-native --prepared --verify
"$P" -B -m preflight.cycle bbob --out ../bench-results/cycle-bbob --verify
"$P" -B -m preflight.priority both --verify
"$P" -B -m preflight.forms --verify
"$P" -B -m preflight.runtime_probe --out ../bench-results/runtime-probe --verify
```

- `python -B -m preflight --out <新文件.json>` 可另存只读核对。运行参考仿真期间可以用 `--partial` 看中间状态。中间状态不能据以确认完整性。
- `python -B -m preflight.bootstrap --images` 核对依赖、原输入和本地 Docker 镜像。去掉 `--images` 无需 Docker。未显式指定 `--install-missing` 时不请求下载。
- `python -B -m preflight.regression --out <新目录>` 复跑项目测试。加 `--upstream` 另跑上游宏布局六组测试，需允许本地回环连接。
- `python -B -m preflight.inspect_fit` 从原始表逐项复查现有 Fit 视图。涉及所有外折，仅供评测端核验。
- `python -B -m preflight.workload --out <新文件.json> --csv <新文件.csv>` 由原索引算工作量。表中三种条件数为备选算例。没有给训练定额或估模型单价。

上述命令中的 `python` 均可替换为 `"$P"`。需要写文件时，使用此前不存在的路径。[原始环境与命令](../transfer_review/SETUP.md)只作上游依据。Mac 版 Alchemy 的运行按下文的 Linux 方式进行。旧版 `transfer` 中部分示例在运行时会生成 Test 预测，测前无需运行。

## 在只有代码的目录中

保留同级的 `transfer_review`、`transfer`、`protocols` 和 `preflight`。仓库版本为 `867a2e6160cba1722a76b146f67fa1e4941e47ac`，其上新增本目录。以下两条只需 Python 3.11 或以上的标准库。

```bash
python3 -B -m transfer_review check
python3 -B -m unittest preflight.test_preflight
```

新机器若需要创建环境，先装 Apple Silicon 版 uv、Node/npm、Git、7zz 或可解压 RAR 的工具、libomp 和 Docker Desktop。当前机器的 7zz 来自 Keka。原建筑仿真还需支持运行 Linux amd64 镜像。按 [版本清单](locks/) 准备的参考命令如下。**只有下面的安装步骤需要网络**，会在仓库同级下载数 GB 公开依赖和原数据。它不会自动生成全部核查记录。

```bash
export PATH="$PWD/../bench-env/bin:$PATH"
python3 -B -m preflight.bootstrap --install-missing --images
P=../bench-env/tools/bin/python
"$P" -B -m preflight.projections --out ../bench-results/materials
"$P" -B -m preflight.inspect_fit --out ../bench-results/fit-recheck.json
```

本机曾在临时目录重装全部项目 Python 环境及依赖，第二次通过缓存完成。`python3 -B -m preflight.rebuild_check --offline --out <新文件.json>` 可在已备齐缓存的 Mac 上重复。这一步复用已核验源文件、系统工具和解释器，未在空白机器重新下载全部资源或重建镜像。不要拷贝现有虚拟环境代替重建。若安装中断并留下半成品，先核对报错的组件，再用单独新目录和 `--home` 复现，保护已完成的证据。

## 按当前方案单独复现两项参考例子

从空的输出目录开始，只在已有 `bench-env` 和 `bench-cache` 后使用。默认只打印命令。这里的“运行”仅指已经核过的参考程序和本地模拟回复。

```bash
python3 -B -m preflight.priority both
```

- `both --run` 从头生成共用材料、两项参考记录和轨迹说明，要求同级 `bench-results` 不存在或为空。耗时较长，包含 1,440 个独立的 Linux 进程环境。不会覆盖本机已有证据。
- 分步时依次用 `shared --run`、`macro --run`、`bbob --run`。分步完成后用 `"$P" -B -m preflight.trace_check --out ../bench-results/trace-reference` 生成两项的轨迹例子。已有材料时直接用 `both --verify`。
- `preflight.priority` 的范围是首批两项与共用材料。前面的 `preflight` 总核查还会检查十项记录、图表、第三方历史资料和新机的独立回放，需要本机完整证据目录。源码包本身不含这些结果。
- 程序接口保留 [宏布局的四个方法](interfaces/macro.txt) 和 [BBOB 的 fmin 回调](interfaces/bbob.txt)。这是供审阅的字段转接草案。两个演示程序只用于回归，解题题面不含其代码。完成七步离线往返后，模型回复与正式模型路由仍未核实。
- `preflight.forms` 可生成六份空记录表。它们便于整理已获允许的输出，未设置门槛、条件或评分权重。

## 单独验证一份已经审阅的 Python 程序

前两项另有 [development](development.py) 入口。可以单独跑完整 Fit 或完整 Dev，以便检查先提交、后反馈的顺序。它不含 Test 选项、模型连接、自动重试、训练次数或计费设置。每个实例都重开不联网的 Linux 容器，仅挂载固定的回调、允许的依赖与一份已审查的程序。这是研究用进程隔离，不适合未经检查的任意代码。

下面以已有的回归例子演示。在仓库根目录运行，准备好 Docker 及同级依赖。输出目录必须是新目录。大规模逐例启动容器可能需要较长时间。

```bash
../bench-env/macro/bin/python -B -m preflight.development macro fit \
  --runtime numeric --solver preflight/interfaces/example_macro.py \
  --out ../bench-results/example-macro-fit

../bench-env/bbob/bin/python -B -m preflight.development bbob dev \
  --runtime numeric --solver preflight/interfaces/example_bbob.py \
  --rng transfer_review/reference/nelder_mead_rng.json \
  --prediction '预期与合并回放时的逐例命中和调用数相同。' \
  --out ../bench-results/example-bbob-dev
```

- 必须显式选环境。[numeric](interfaces/numeric.txt) 是两项均已试过的 Python 3.13.7、NumPy 和 SciPy。宏布局另可选 [core](interfaces/core.txt)，只含 Python 3.11 标准库。这里使用的依赖环境、单次跑完整个分区和示例代码都没有被指定为正式实验约束。
- 宏布局按参数名匹配坐标。BBOB 要提供可复核的原生建议起点随机状态。命令中的文件只为重现已知程序。正式重复如何生成和配对起点另定。向量由程序选择，未强制查询起点，尚有预算时评估返回点也会扣次数。
- 每次 Dev 事先登记预期。程序快照、接口、环境及预期写进 `registered.json`。结果有 `cases.csv` 和 `summary.json`，BBOB 另有 `targets.csv`。独立的 `diagnostics/` 存放每实例的程序打印和错误输出。它们只供评测端查验，[记录说明](interfaces/recording.txt)建议用简短事件说明触发了什么。诊断内容不代表行动一定发生，仍要对照程序与真实调用。以程序出口、最后一条结果及日志判断执行是否成功，不能只看文件夹存在。
- Dev 只有 `dev-offer.json` 是拟回传指标。Fit 可以单独导出下面的可见观测草稿。两者都不自动发送。**不要把原始运行目录发给训练者。** 其中含 BBOB 真正的题号、宏布局的修复后坐标等内部信息。

```bash
P=../bench-env/tools/bin/python
"$P" -B -m preflight.fit_view macro --input ../bench-results/example-macro-fit \
  --out ../bench-results/example-fit-view
"$P" -B -m preflight.fit_view macro --input ../bench-results/example-macro-fit \
  --out ../bench-results/example-fit-view --verify
```

每个 `entry_*.jsonl` 第一行是接口的公开起始数据，随后每行是一笔合法评价的输入和观测。BBOB 包括评测端代为评价返回点的记录，不表示程序读取了返回后的观测。文件按这些公开内容的哈希编号，去掉跨题运行次序和原题号，题内顺序不变。宏布局保留原题本来允许的电路名、种子和耗时。展示顺序、Fit 读法、Dev 回传粒度等都是待审草案。

本机核查资料齐全时可运行 `"$P" -B -m preflight.phase_check --verify` 逐步读回分开运行的两项记录，与合并回放和原生计分对照。耗时高于只读主检查。运行 `"$P" -B -m preflight.raw_coco --split` 可直接从 COCO 原始文件独立复算 14,688 条目标记录和 24 条 Dev 曲线。不加 `--split` 时只读取合并参考结果。另可运行 `"$P" -B -m preflight.runtime_probe --out <新目录>`，用固定回包检查提前返回、重复及超出预算时的计数和日志。去掉示例中的尖括号，改为未使用的路径。

## 在这台 Mac 上运行 Alchemy 参考核查

宿主管理输入，实际计算使用已安装的 Linux arm64 依赖。它只回放 Fit 与 Dev 的公开动作。Test 只做重置与静态结构核对。下面命令默认把 JSON 打印到终端。

```bash
docker run --rm --pull=never --read-only --network none --cap-drop ALL \
  --platform linux/arm64 --tmpfs /tmp:mode=1777 -w /source \
  -v "$PWD:/source:ro" -v "$PWD/../bench-cache/alchemy:/native:ro" \
  -v "$PWD/../bench-cache/alchemy-linux/deps:/deps:ro" -e PYTHONPATH=/deps \
  python:3.11.18-slim-bookworm python -B -m transfer_review.checks.alchemy \
  --cache /native/cache --events /native/agent_events.tar.gz
```

## 文件和职责

| 入口 | 作用及边界 |
|---|---|
| [audit](audit.py) · [regression](regression.py) | 校验原始索引、依赖、Fit 视图、回执、评分核对及测试日志。证据不全时不会生成成绩 |
| [projections](projections.py) · [inspect_fit](inspect_fit.py) | 读回真实 Fit 表，单列每个外折。题面草稿只取指定共同事实，没有选择要投放的折 |
| [acceptance](acceptance.py) · [priority](priority.py) · [trace_check](trace_check.py) | 文字摘要分支、登记后核对参考程序、复查已记录动作。这里没有正式模型接入口 |
| [flow](flow.py) · [cycle](cycle.py) · [clients](clients.mjs) | 先验、Fit、登记、Dev、修订、冻结与两个新会话。CLI 使用禁外网容器和本地假响应。只有 `--verify` 才是纯回读 |
| [bridge](bridge.py) · [bbob_panel](bbob_panel.py) | 固定参考程序及其运行边界。对照同一目标端的两套参考优化器，识别不同平台的数值差异 |
| [development](development.py) · [fit_view](fit_view.py) · [phase_check](phase_check.py) | 单阶段程序验收、分离公开观测、复算参考轨迹。Fit 导出不会选中 Dev 或 Test |
| [control](control.py) · [predictions](predictions.py) · [aslib_wire](aslib_wire.py) · [pbo_vm](pbo_vm.py) | 其他任务的接口和非 Test 示例。不能直接接收任意模型代码 |
| [workload](workload.py) · [原生口径](../transfer_review/protocol.md) | 分清查询、有效推进、预测点、程序份数和模型费用 |
| [reports](reports.py) · [trace_page](trace_page.py) · [choices](choices.py) | 从工作目录中的 Markdown、轨迹证据和任务索引生成本地阅读页。报告使用原版样式和 Pandoc，两份交互演示可离线查看 |

## 判断边界

- 真实数据的参考方法复算只能说明接口、计数与评分可复查。模拟回复只证明所测请求的传递与隔离。二者都不证明模型已经找到了规律。
- 校验参考记录时会在评测端读取既有全量归档、静态元数据和索引。新策略仅在协议得到确认之后才能用于 Test。不要把按折重叠的目录、评分表或这一整套核查档案发给模型。
- 核对模型标识、服务、费用、训练额度和 Dev 回传字段后再决定接入。这里没有保存或索要密钥，也未安排自动运行。
