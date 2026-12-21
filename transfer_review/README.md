# 黑盒规律发现评测 · 换机指南

**目标**　检查 Agent 在 Fit 中提出的规律，经过 Dev 验证和修订后，是否真的进入策略并改善新实例的原生得分。

| 想了解什么 | 从这里开始 |
| --- | --- |
| 发题、给反馈、怎么对照、怎样判断用了规律 | [完整协议](protocol.md) · [离线阅读版](protocol.html) |
| 十项任务各跑了哪些检查、哪些地方容易错 | [核查与小实验](verification.md) · [带图表的阅读版](verification.html) |
| 在目标机器准备数据，按任务运行原始核查 | [环境与命令](SETUP.md) |
| 审查待定设置 | 用浏览器打开 [离线核对表](review.html)，可导出并载入本地 JSON |
| 对照提示和代码 | [五段提示](prompts.md) · [训练记录与材料交接](review.py) · [无模型自检](test_review.py) |

GitHub 上直接读 Markdown。下载后可打开 `protocol.html`、`verification.html`、`review.html`，不用起服务器。

## 这次改了什么

- 沿用 Train 包含 Fit 和 Dev、Test 留出的框架。把训练内验证写成“先登记候选和预期，再取回执，再修订”。明确题内动作反馈和训练端可见的验证结果。
- 保留独立解题参照。把“全部可传经验、仅规律、去掉规律”作为候选，允许讨论公式、参数、程序、技能和记忆。优先建议审议从同一冻结版本比较全部经验与去掉规律后的差别。尚未选定正式条件。
- 单独列出十项的题内起点、动作、预算、计分、划分和例外。交叉验证保留全部外折清单，首轮单折仍待选。三个入口各三次、十项均保留时有 90 个位置，未乘条件数。
- 旧 [A/C 方案](../transfer/README.md)及 [原实现入口](../protocols/README.md)原样保留，旧的 414 份程序计划不能直接当作修订版任务单。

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

## 记录意见与复核

核对表是一个离线文件。下载的草稿请保存在仓库外，不要填写密钥。命令行也可从 [空表](review.blank.json)复制一份，参考[字段含义](questions.json)。普通字段填文字或留 `null`。外折填整数，或用 `{"method":"已讨论的选法"}` 或 `{"excluded_reason":"不保留的依据"}` 记录意见。MovieLens 的 u1 至 u5 对应数字 1 至 5。

```bash
python -B -m transfer_review questions
python -B -m transfer_review review transfer_review/review.blank.json
```

用自己的草稿路径替换最后一个参数即可检查格式。命令不会输出填写内容。字段齐全不代表已经审定，核对表不具备执行权限。

## 正式运行还缺什么

本包现成能做的是原始接口与历史评分核查、训练记录演练、候选版本和材料分发检查。尚未接通正式 CLI 调用、训练成本执行器、隔离容器和十项正式 Test 策略调度。训练资源、验证次数与选版、状态继承、实际模型及若干评分规则需要先审定。直接沿用旧提示或旧批量任务会改变研究问题。

**安全边界**　整个仓库只给评测宿主使用。不要把索引、原始标签、历史分数、旧策略和审查资料挂载到参测者工作区。离线检查不需要任何 API 密钥。
