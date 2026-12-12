# BOPTEST v0.9.0 · 代表场景基线

[基线配置](https://github.com/ibpsa/project1-boptest/blob/v0.9.0/baselines/config.json)中有 7 栋建筑，共 20 个建筑与时段的组合。每个按 constant、dynamic、highly_dynamic 三档电价分别初始化，共 60 场。场景内观察温度、滞后和设备响应，原版空控制器仅让设备沿用内置控制。该基线用来验收仿真和 KPI，不能证明有 Agent 学到了建筑规律。

## 运行条件

CPU 版 Ubuntu 22.04 x86-64。FMU 包含 Linux 动态库。Python 3.11.18、PyFMI 2.14.1、NumPy 2.1.0、pandas 2.2.3 及其依赖在 [linux-64.txt](linux-64.txt) 固定，不建议与 COCO、Alchemy 混装。测试使用 micromamba 2.10.0。`compat.sh` 会校验三个 Ubuntu 包，私有目录解包，不覆盖系统库。下载需要网络。若源站迁移，使用相同散列的缓存，不要给新版库强行改名。

在仓库根目录使用 Bash 和单独的环境执行。确保包含 `dpkg-deb`、curl、sha256sum 和 micromamba。复跑已有环境时省去首次安装步骤。

```bash
set -e
mkdir -p tmp
ENV="$PWD/tmp/bop-env"
micromamba create -y -p "$ENV" -f protocols/boptest/linux-64.txt
bash protocols/boptest/compat.sh "$PWD/tmp/bop-compat"
export LD_LIBRARY_PATH="$PWD/tmp/bop-compat/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONNOUSERSITE=1
PY="$ENV/bin/python"
"$PY" -m protocols execute boptest fetch --root tmp/bop-original
"$PY" -m protocols execute boptest check --root tmp/bop-original
"$PY" -m protocols execute boptest run --root tmp/bop-original --output tmp/bop-kpi
"$PY" -m protocols execute boptest verify --root tmp/bop-original --output tmp/bop-kpi
```

`fetch` 按 [上游目录](upstream.json) 拉取必要文件，逐个核对 Git blob。也可将 v0.9.0 的干净源码作为 `--root` 并从 `check` 开始。不要从不可信来源执行 FMU。每个场景用新的子进程与临时目录，避免模拟器同名文件冲突。只在 `run` 中可用 `--jobs N` 并行不同场景，默认 1。并行影响耗时。完整有效的结果可用 `--resume` 接续。`--building` 只复核指定建筑，检查、运行、验证用同一参数及单独的输出目录，不能标作全套。分机完成时保留各目录后，将各独立场景 JSON 汇入一个空目录，不拷贝分组 summary.json，最后用全套 `run --resume` 和 `verify` 检查 60 个唯一场景。

## 初始化、动作与终止

1. [代表场景脚本](https://github.com/ibpsa/project1-boptest/blob/v0.9.0/baselines/run_baselines.py#L43-L63)以旧位置参数调用 [control_test](https://github.com/ibpsa/project1-boptest/blob/v0.9.0/examples/python/interface.py)，与该版本新增首参 testcase_name 的签名不匹配。此处通过同版 [TestCase](https://github.com/ibpsa/project1-boptest/blob/v0.9.0/testcase.py) 和原版 baseline 控制器在本机直接调用同一模拟器。REST 服务链未由此验证。
2. 由建筑自带 `days.json` 读取代表日 D，核对 FMU 自带配置。调用 `set_scenario`，气象预报不确定性关闭。从 D−14 日开始预热 7 天，D−7 至 D＋7 日为 14 天计分窗。
3. `run_single_case` 的默认 length 是 86,400 秒，step 取 length。因此本路线每个有效控制步为一天。第 14 个有效步后再 `advance` 一次，接收空字典并确认时钟未前进。该调用补足第 14 个控制耗时样本。FMU 默认通信间隔和内部积分或输出采样频率均不等同于本次控制步长。
4. 读取原生 `get_kpis`，逐场保存热不适、室内空气质量不适、能耗、成本、排放、三类供能峰值和控制耗时比。缺少该能源系统的峰值保留 null，其余必须有限。`time_rat` 不与 REST 往返耗时比较。没有自行设置综合权重。

## 哪些对照成立

- 这个版本的 [testcases](https://github.com/ibpsa/project1-boptest/tree/v0.9.0/testcases) 总范围更大。不能把覆盖 60 场写成已验证全部九栋。仅切换电价可能复用同一物理轨迹，同楼不同代表时段也可能重叠。
- 上游历史 [CSV](https://github.com/ibpsa/project1-boptest/tree/v0.9.0/baselines/csv) 与本路线的控制调用间隔来源不同。7 张表共 3,453 行。按建筑、日键、日号、电价严格连接，只有 54 场能唯一匹配。singlezone_commercial_hydronic 的两个日号是 42、308，历史表标签对应 15、275。剩下 6 场保持无参照。
- 输出 `difference` 只给键匹配且双方均有值的物理 KPI 差值。匹配场景键不代表轨迹或 KPI 相同，不使用自定阈值给出“通过率”。

## 本机复验

三套本机临时 Linux 环境分担 60 场。部分多区域场景用多个独立进程并行。在 2 GiB 内存的环境同时导出五场水暖仿真的结果时，可用内存一度只剩 12 MiB，增加临时交换空间后完成。低内存主机建议保留默认单进程。控制耗时比受硬件和并行度影响，仅用于排查。

[逐场数据](../evidence/boptest.csv)中，20 组同一建筑同一时段在三种价格下的能耗、室内空气质量不适、热不适、排放与供能峰值均逐项相等，每组的费用都有变化。此观察只适用于本次内置控制器，不可据此省去价格敏感控制器的闭环重跑。

54 个历史场景键匹配项中，`tdis_tot`、`idis_tot`、`ener_tot` 的最大绝对差分别为 0.830509、79.280143、0.092795，均出现在 multizone_residential_hydronic。并未证明具体成因，不能据此宣称复现了上游 CSV 的精确数值。
