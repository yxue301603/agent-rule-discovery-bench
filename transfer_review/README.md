# 参考数据与接口核查

当前评测采用[四组定稿协议](https://github.com/yxue301603/agent-rule-discovery-bench/blob/main/transfer_v2/PROTOCOL.md)。本目录保留原生数据索引的校验程序、参考回放和配套资料。

| 想了解什么 | 从这里开始 |
| --- | --- |
| 核查时使用的协议草稿 | [归档文本](protocol.md) · [离线阅读版](protocol.html) |
| 十项任务各跑了哪些检查、哪些地方容易错 | [核查与小实验](verification.md) · [带图表的阅读版](verification.html) |
| 准备数据并按任务核查 | [环境与命令](SETUP.md) |
| 查看归档的核对表 | 用浏览器打开 [离线核对表](review.html)，可导出并载入本地 JSON |
| 对照提示和代码 | [五段提示](prompts.md) · [训练记录与材料交接](review.py) · [无模型自检](test_review.py) |

GitHub 上直接读 Markdown。下载后可打开 `protocol.html`、`verification.html`、`review.html`，不用起服务器。

## 不装依赖即可核对

从包含 `transfer_review/`、`transfer/`、`protocols/` 的目录执行。使用 Python 3.11 及以上。只拷本子目录会缺原始索引与参考文件。

```bash
python -B -m transfer_review check
python -B -m unittest discover -s transfer_review -t .
python -B -m transfer_review rehearse
python -B -m transfer_review budgets
python -B -m transfer_review plan --tasks macro bbob --details
```

- `check` 校验发布清单、旧索引与证据的一致性。正常输出含 10 个任务、23 个归档范围、27 个空白待核字段和 `launch_enabled=false`。
- `rehearse` 用宏布局的既有记录演练一次提交、回执和冻结，刻意不交付任何规律。输出 `no_material_difference` 表示两边可用材料相同。这里的空回执和软件样例不规定正式实验的反馈或组别。
- `budgets` 区分新查询、环境动作、输入点和批量记录，展示全部候选外折。每个入口和重复都应用同一任务约定。
- `plan` 只数潜在位置。示例中的两个任务共 18 个位置，不会选模型、条件、折号或开始训练。

**安全边界**　整个仓库只给评测宿主使用。不要把索引、原始标签、历史分数、旧策略和审查资料挂载到参测者工作区。离线检查不需要任何 API 密钥。
