# BBOB 跨组方法迁移

**第二项能力**　Agent 在一批黑盒上探索后，能否改进自己发现规律的方法，从而用同样的评价次数更快解决未见过的一组函数？

每次训练在探索前保存 M0，探索后由同一训练者选定 M1。三位独立的测试者分别从共同环境开始。A 不继承训练文件，M0 和 M1 各只拿到对应的方法与依赖。主比较为 **M1 − M0**。

本目录独立于[第一项的同函数协议](../PROTOCOL.md)。两项共用[原始题号](../transfer/index/bbob.csv)，各自定义训练单元和测试条件。这里的分组和成绩不与第一项的 H、R、P 合并。

- [评测方案](DESIGN.md) 解释五折、交接、目标命中率、ERT 和推断边界。
- [五折分工](schedule/folds.csv)和 [30 个训练单元](schedule/units.csv)列出每折的函数、实例和查询额度。另见[机器可读的配置](schedule/design.json)和[计划规模](schedule/summary.json)。
- [执行接口](HOST.md) 说明哪些信息可见、怎样记录开销和缺失、怎样读取回执。
- [事后评审表](REVIEW.md) 说明怎样区分先验知识、调试收益和根据反馈发现规律。

## 已准备的内容

| 文件 | 用途 |
| --- | --- |
| `design.py`、`plan.py` | 读取原题索引，生成五折、30 个单元、270 个训练位置、6,480 个三组配对。 |
| `prompts.py` | 训练前、探索中及 Test 的公共文字，每个维度单独提供。 |
| `handoff.py`、`boundary.py` | 保存方法文件原件，记录 Fit 次数和 Dev 请求，隔离各组输入，绑定相同的测试起点与随机源。 |
| `records.py`、`metrics.py`、`report.py` | 接收评测端已核实的原生记录，按题计算第一次命中，形成逐题、按折、按维度和按重复的汇总。 |
| `coco-grid.json` | 原项目使用的 51 个 COCO 浮点阈值，读入时核对原始字节。 |

## 生成题单

在仓库根目录执行。建议 Python 3.11 或更新版本。材料生成和回执统计只需标准库。

```sh
python3 -B -m bbob_crossgroup plan --out prepared_crossgroup
```

输出目录必须尚未存在。命令会在 `prepared_crossgroup/` 生成上面的四份排期文件，以及逐题清单、配对表、参测文本和空白记录表。生成题单不需要 COCO、Docker、模型或密钥，也不会查询黑盒。`report` 只读取已核实的真实回执，详见[执行接口](HOST.md)。

## 执行

用 `python -m bbob_crossgroup doctor --cache "$CACHE"` 检查隔离环境，用 `python -m bbob_crossgroup template --out cross.private.json` 生成未填写的配置。`slots` 填 `"all"` 表示 270 次独立训练，亦可明确列出 `train.csv` 中的完整训练编号。每个编号包含一位训练者和 A、M0、M1 三位独立测试者。

训练者在接收 Fit、Dev 信息前用 `prior` 指出方法和依赖路径。之后通过 `save` 存版、按需 `dev` 验证、`select` 选版。可直接选 v0。有方法但没附可执行入口时，可以交接方法，申请 Dev 时需指定保存点中的可执行程序。M0 或 M1 缺失时不拿其他包替代。A 始终从空白工作区开始。

[共同执行指南](../bbob_runner/README.md)给出三套 CLI 的依赖、正式命令和断点处理。主表先看 `M1_minus_M0_pp`。`plan` 输出的 `execution_enabled=false` 仅表示生成计划不会派发任务。独立的 `run` 和 `resume` 需要核对过的运行清单和凭据。
