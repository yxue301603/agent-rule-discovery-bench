# 十项任务的划分与原始依据

## 十项名单和实际划分

Train 包含 Fit 和 Dev。Fit 用于探索，C 可在训练期间反复提交 Dev，验证并修正假设，Test 独立计分。**表中的 Dev 已算进 Train，不要重复相加。** 自划任务以约 40%、30%、30% 为目标，按自然分组取整。原生有外折、时间边界或元划分的优先保留。

| 任务与统计单位 | Train 总量 | 其中 Fit | 其中 Dev | Test | 这组测试究竟换了什么 |
| --- | ---: | ---: | ---: | ---: | --- |
| [宏布局 · 电路](index/macro.csv) | 8 | 5 | 3 | 4 | 换电路。两个起点一起划分 |
| [COCO BBOB · 函数、维度、实例组合](index/bbob.csv) | 1,440 | 864 | 576 | 720 | 同函数同维度换实例。每组 15 个中分 6、4、5 |
| [Symbolic Alchemy · 局](index/alchemy.csv) | 700 | 400 | 300 | 300 | 换局换规则记录。局内十轮换物品 |
| [IOH/PBO · 函数](index/pbo.csv) | 16 | 8 | 8 | 7 | 换二进制优化函数族，维度和变体整组保留 |
| [HPO-B · 搜索空间与数据集组合](index/hpob.csv) | 849 | 758 | 91 | 86 | 原版 v3 留出组合，每个测试组合 5 个起点 |
| [BOPTEST · 建筑](index/boptest.csv) | 5 | 3 | 2 | 2 | 整栋楼留出，所有日期和电价跟楼走 |
| [NAB · 时间流](index/nab.csv) | 41 | 23 | 18 | 17 | 整类来源留出，按时间依次报警 |
| [ASlib SAT12-INDU · 每个外折的 SAT 实例](index/aslib.csv) | 1,050–1,051 | 700–701 | 349–351 | 116–117 | 按原十折轮换，一共 1,167 题各测一次 |
| [MovieLens 100K · 每个外折的评分](index/movielens.csv) | 80,000 | 60,000 | 20,000 | 20,000 | 按原五折轮换，预测未给出的评分 |
| [M4 · 时间点](index/m4.csv) | 24,002,047 | 22,724,330 | 1,277,717 | 1,277,717 | 每条序列按时间拆开，全部 100,000 条序列都参加 |

**小样本限制。** 宏布局的 3 张开发电路只有 6 个起点。楼宇的 2 栋开发楼对应 7 个建筑时段、21 个电价场景，仍只有 2 栋楼。不能用起点或电价把样本量放大。楼宇逐楼列出结果，仅作为换楼部署的补充证据。

### 精确到题目的规则

| 任务 | 划分如何复现 |
| --- | --- |
| 宏布局 | Fit 为 adaptec1、adaptec4、bigblue4、superblue1、superblue4。Dev 为 adaptec3、bigblue1、superblue16。Test 为 bigblue2、superblue5、superblue7、superblue18。避开 11 月两轮正式实验用过的六张电路。两个种子均为 2、3 |
| BBOB | 在 24 个函数、2/3/5/10/20/40 维的每种组合中，Fit 取实例 1、2、3、101、102、103，Dev 取 4、5、104、105，Test 取 106–110。所有组沿用同一划分，模型不接收函数编号、实例编号或同族标签 |
| Alchemy | 按官方化学规则字段的原始序列化内容分组，保留整局。1,000 局有 920 种不同记录，Fit、Dev、Test 分别 368、276、276 种。按组大小降序、散列升序，优先填入剩余比例最大的集合。不同记录仍可能在行为上等价 |
| IOH/PBO | Fit 为 F1、F4–10，Dev 为 F2、F11–17，Test 为 F3、F18–23。分别覆盖 OneMax 系列、LeadingOnes 系列及其他结构。每函数保留 4 个维度 × 11 个实例。部分变换对某些算法等价，所以只按函数解释迁移 |
| HPO-B | 原 meta-train 对应 Fit，meta-validation 对应 Dev，meta-test 对应 Test。测试的 46 个数据集编号中，43 个也在训练侧其他搜索空间出现。结论限于新组合。Fit 中 6 项、Dev 中 1 项反馈全相同，保留原数据，不套用分母为零的测试归一化公式 |
| BOPTEST | 只使用 v0.9.0 的代表配置。Fit 为 bestest_hydronic、bestest_hydronic_heat_pump、multizone_residential_hydronic。Dev 为 bestest_air、singlezone_commercial_hydronic。Test 为 multizone_office_simple_air、twozone_apartment_hydronic。场景数依次 18、21、21 |
| NAB | Fit 用云监控和广告交易流，Dev 用两类人工序列及交通流，Test 用已知原因的真实异常和社交平台流。检测器逐点推断，不能提前看到后面的值 |
| ASlib | 外折 k 作为 Test，循环顺序的后三折作为 Dev，其余六折作为 Fit。第 9 折测试时，Dev 是 10、1、2。各外折从空状态重启，测试实例只在自己的外折计分一次 |
| MovieLens | 原始 u1–u5 的每一折测试评分不变，顺序的下一折用作 Dev，余下三折作为 Fit。第 5 折测试时，第 1 折是 Dev。留出的是评分，用户和电影都可能见过 |
| M4 | 原始训练段最后一个预测窗口作 Dev，更早部分作 Fit，官方未来窗口作 Test。年、季、月、周、日、小时分别留 6、8、18、13、14、48 个点。索引从 1 开始，首尾都计入。测试使用截至当时全部历史，不能用未来值训练 |

分配依据包括用户确认的比例、原始边界、整组隔离和已有暴露情况。具体电路、楼宇和实例编号由本次定稿选定。**这些是项目的划分。** 已公开的原始数据、历史程序或先前复验可能接触过其中一些题。这里的留出只保证 当前计划内的隔离，无法证明大模型预训练时没见过它们。

## 任务里能做什么，按什么打分

| 任务与原始依据 | 一次怎么做、何时停 | 主要看什么 |
| --- | --- | --- |
| [宏布局](https://arxiv.org/pdf/2610.12183) | 每个起点给 50 个已评分布局。移动 32 个模块，由原环境修复并返回线长，新增 200 次评价 | 原始线长越低越好。用原版参照归一化，过程 70% 加终点 30%，先平均同电路种子再平均电路，越高越好 |
| [COCO BBOB](https://numbbo.github.io/coco-doc/experimental-setup/) | 给维数和原始搜索接口，提交坐标、取函数值。无额外已评价点。每实例累计上限 100 × 维度，重复点、重启和最终验证均计入。先到上限就停，原生终止信号和策略提前结束保留 | 记录达到各精度目标所用评价次数，保留官方 ERT、ECDF 及未命中。原版没有统一硬上限，100 倍是本项目的统一上限 |
| [Alchemy](https://github.com/google-deepmind/dm_alchemy/tree/68a26254b5c0f15e84fa0c15d66bf0c626ede8e0) | 给可见石头和药剂，40 个原动作。每轮 20 步，同局 10 轮保留状态，换局清空。观察物品变化与奖励 | 每局累加 200 步奖励，再平均局回报，越高越好。测试中不改策略权重 |
| [IOH/PBO](https://arxiv.org/pdf/1912.09237) | 选择二进制串，得到目标值。每组实例 1–6、51–55 各跑一次。长度 16、64、100 时上限 100n²，625 时上限 5n²。每次重新初始化 | 保留固定目标的命中用量和预算内最好值。2019 论文指定的 23 个函数范围，与新版完整库分开 |
| [HPO-B v3](https://github.com/machinelearningnuremberg/HPO-B/tree/f16c0c52c27ba4e928dd3ad648231726cb06a9ab) | 五套初始化，每套先给 5 个配置，再从候选池选下标。按仓库示例最多新增 100 次，接口默认值是 10。每次建议后检查命中，提前结束后补齐曲线不增加查询 | 归一化遗憾越低越好。先在空间内平均，再对 16 个空间等权平均。测试仅复用冻结的训练产物，逐轨迹重置 |
| [BOPTEST](https://github.com/ibpsa/project1-boptest/tree/v0.9.0/baselines) | 先预热 7 天，再控制 14 天，代表基线每天一步。每场重新初始化。最后另发一次不推进时钟的终止确认 | 能耗、热不适、空气质量不适、费用、排放、适用峰值和耗时比分开报，不合成总分。直接调用模拟器的耗时不与网络调用耗时混用 |
| [NAB](https://github.com/numenta/NAB/blob/master/nab/optimizer.py) | 每条流从头依次读取。按官方预热规则和异常窗口，逐点输出异常分。三个评分偏好分别只在 Dev 调阈值，冻结后给 Test 打分 | 原版偏好分开报告。按对应测试流计算同范围空检测器、完美检测器基准。严禁在整库或 Test 重选阈值。不能与官方全库调参成绩直接比较 |
| [ASlib](https://github.com/coseal/aslib_data/tree/master/SAT12-INDU) | 用可用特征从 31 个求解器中选择。计入特征成本和预解，按场景 1,200 秒截止，使用原运行记录 | PAR10 越低越好，超时按十倍截止时间处理。求解器时间不等于模型写程序的用时 |
| [MovieLens](https://files.grouplens.org/datasets/movielens/ml-100k/README) | 给出相应训练评分，一次输出留出用户与电影组合的评分，测试真值只给评分器 | 按[评分预测研究](https://arxiv.org/abs/2611.39145)使用 RMSE，越低越好。保留每折结果。数据集给出折，未规定唯一指标。不沿用旧版主动询问和推荐排名 |
| [M4](https://github.com/Mcompetitions/M4-methods) | 只给历史，按原频率一次预测指定窗口。全套提交，不逐点返还真值 | 保留比赛的 sMAPE、MASE 和相对 Naive2 的 OWA，越低越好。按原版分频率和整体汇总 |

**项目调整**　 A、C 两组均写出程序、在本地运行。项目自划 Fit/Dev/Test，优先保留官方外折、官方留出或时间边界。COCO 增加查询上限。NAB 仅在 Dev 校准。没有新增统一 30 分钟限制，也没有新增摘要 2,000 字上限。实际 CLI 的平台上限、执行时间和异常都需记录。原版未给统一限制的地方不自行加数值。

### 选题判断

| 能力 | 主要证据来自 | 原因与限制 |
| --- | --- | --- |
| 从单题反馈调整行动 | 宏布局、BBOB、IOH/PBO | 分别观察线长、连续函数和位串。换电路、换同函数实例、换函数族的含义不同 |
| 同一隐藏规律换物品 | Alchemy | 原生局内规则持续十轮。跨局留出按规则记录分组，避免重复记录直接进入测试 |
| 利用过去任务或动态反馈 | HPO-B、BOPTEST、NAB | 分别考察搜索经验、楼宇滞后与时序异常。不同楼宇或序列未必共用相同方程 |
| 用冻结程序解决留出问题 | ASlib、MovieLens、M4 | 提供算法选择、偏好建模、时间外推的对照。这三项不直接证明 Agent 在测试阶段通过交互发现规则 |

筛选时检查 2026 年实测、隐藏结构、独立样本、剩余空间、原版可运行性和互补性。近期证据见 [AgenticBBO](https://arxiv.org/pdf/2610.12183)、[IOH 六题研究](https://arxiv.org/pdf/2612.04773)、[RIME](https://cmu-aire.github.io/RIME/)、[HPO-B 实现](https://github.com/amazon-science/tabpfn-automl2026/blob/0cdc0809f4b12fd017ce3ac0892eaa9491b137a5/experiments/workers/hpob_worker.py)、[楼宇研究](https://researchportal.hkust.edu.hk/en/publications/decision-focused-learning-for-building-hvac-model-predictive-cont/)、[NAB 研究](https://www.sciencepg.com/article/10.11648/j.ajris.20260101.13)、[SAT12-INDU 研究](https://drops.dagstuhl.de/storage/00lipics/lipics-vol379-cp2026/html/LIPIcs.CP.2026.38/LIPIcs.CP.2026.38.html)、[MovieLens](https://arxiv.org/abs/2611.39145)和 [M4](https://link.springer.com/article/10.1007/s10479-026-07291-x)。部分仅覆盖同系列的子任务。**十项是本项目定稿的研究范围，不能声称十项都有同版本、同划分的最新最强成绩或均已证明尚有大幅提升空间。**
