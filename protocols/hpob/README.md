# HPO-B · 离散 v3 测试端

[原论文第 6 节](https://datasets-benchmarks-proceedings.neurips.cc/paper_files/paper/2021/file/ec8956637a99787bd197eacd77acce5e-Paper-round2.pdf#page=6)规定迁移实验使用 v3 的元训练、元验证与元测试划分。这里调用[原版 HPOBHandler.evaluate](https://github.com/machinelearningnuremberg/HPO-B/blob/f16c0c52c27ba4e928dd3ad648231726cb06a9ab/hpob_handler.py)，使用[示例中的 100 次](https://github.com/machinelearningnuremberg/HPO-B/tree/f16c0c52c27ba4e928dd3ad648231726cb06a9ab)。函数默认参数为 10，必须显式指定 100。

## 运行

在仓库根目录，用独立环境，按顺序执行。需要 Python 3.11 及以上，验证用 Windows CPython 3.13.7。`check --all-splits` 会将三份 JSON 读入内存，建议预留数 GB。若仅核验评分端，可在准备和检查时均省去 `--all-splits`。

```sh
python -m pip install -r protocols/hpob/requirements.txt
python -m protocols execute hpob prepare --cache tmp/hpob --all-splits
python -m protocols execute hpob check --cache tmp/hpob --all-splits
python -m protocols execute hpob run --cache tmp/hpob --output tmp/hpob-results.json
python -m protocols execute hpob verify --cache tmp/hpob --output tmp/hpob-results.json
```

`prepare` 从固定版本取两份代码和[数据](https://huggingface.co/datasets/Sebastianpinar/hpob/tree/6b7a3fe1798b8058878f915e292a617be40f849b)。离线时给该命令附加 `--source-zip <官方源码包> --data-zip <hpob-data.zip>`。每个文件核对 SHA-256，既有文件有差异则停止。原包可以从[代码快照](https://codeload.github.com/machinelearningnuremberg/HPO-B/zip/f16c0c52c27ba4e928dd3ad648231726cb06a9ab)和[数据镜像](https://github.com/sebastianpinedaar/hpo-data/raw/refs/heads/main/hpob-data.zip)取得。下载结束后其余操作均在本机完成。

## 什么可以学

| 边界 | 允许的操作 |
| --- | --- |
| 训练 | 非增强元训练集 758 个空间与数据集组合。可研究同一搜索空间中参数敏感性、配置排序和跨数据集共性 |
| 验证 | 91 个组合。只在这里调方法的超参数，再冻结方法。检查组合键互斥并不保证同一数据集从未出现在别的搜索空间 |
| 测试 | 16 个空间共 86 个组合，各用 test0–test4 五套初始点，合计 430 条。每条新建方法对象，禁止读隐藏验证分数、输出或其他测试轨迹。五个起点只用于稳定性 |
| 单步 | 先给五个配置与归一化分数。每次收到 `X_obs, y_obs, X_pen`，返回当前待测集合中的一个非负整数下标。上游移除该配置并揭示得分。不能返回全局索引 |
| 停止 | 追加上限 100。上游在每次动作后检查命中，即使起点已经包含最大值也会再调用一次。命中后补齐最优历史，补齐项不消耗查询。没有另设墙钟上限 |
| 评分 | 原生历史含一个初始检查点和 100 个追加检查点。扣除初始点后逐轮求 1 减归一化历史最优。先在空间内对任务与初始化取均值，再对 16 个空间等权平均，越小越好 |

`run` 默认调用上游 RandomSearch。它没有用训练数据，只验证 v3 测试端。论文的非迁移算法比较使用 v2，不能声称这里是完整的 v2 比赛或已经证明了迁移。单方法不报告跨方法排名。原生起点不固定算法内部随机数。请保留每次生成的新文件，`verify` 会独立重放剩余池下标，检查停止、轨迹、逐空间曲线与总曲线。

可在 `run` 和 `verify` 中追加 `--file <已冻结的策略.py>`。文件导出无参 `Method`，实现 `observe_and_suggest(self, X_obs, y_obs, X_pen)`。该接口仅适用于受信任的本地代码。实现可自行装载由元训练和元验证生成的固定工件，工件版本需另行保存。校验器核对入口文件和结果，无法识别全局变量、外部工件变化或越权读文件。正式测试须把隐藏数据与待评程序隔离。
