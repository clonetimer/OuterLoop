# 跨实验对比与独立重复统计

比较两个实验时，先确定要回答的问题。要看哪几项任务变好了、哪些任务出现退化，使用 `experiment-compare`。要估计同一冻结候选在独立重复运行中的波动，使用 `experiment-replicate`。后者要求在实验前保存独立的研究方案与文件摘要。两条命令都只读输入，结果不产生审批或发布决定。

## 跨实验逐项对比

在[本地工作台](WORKBENCH.md)分别创建四代和六代实验。也可以从 CLI 向两个实验的 `series` 目录读取已完成的记录。

```bash
outerloop experiment-compare \
  --left trial-a/series --left-index 4 \
  --right trial-b/series --right-index 6 \
  --output reviews/a4-b6.json
```

两个代次都从 1 编号。不指定某一边的代次时，默认使用该侧末代，包含被拦截或待审批的候选。原始记录需要连续编号，每个系列具有 2 至 100 代。若存在历史审核记录，命令将复核整个系列的判定。旧系列没有历史审核记录时，命令检查冻结资产、证据摘要和已保存的逐项评分。

两边必须具有相同的任务指纹、任务版本、评分器版本、模型、运行配置摘要、选定代次的 R0 指令摘要和逐项任务编号集合。两侧系列不得复用会话。行顺序不影响结果。任意一侧截至选定代次曾把某任务标为关键时，该任务的跨实验退化就按关键任务统计。

差值一律为右侧减左侧。以下字段使用同一组配对任务，所有任务等权。

| 字段 | 含义 |
| --- | --- |
| `mean_delta` | 两次 R1 的逐项得分差均值 |
| `baseline_delta` | 两次 R0 的逐项得分差均值。同样的基线指令也可能得到不同观测分数 |
| `gain_delta` | 右侧 R1 相对 R0 的平均增益，减去左侧 R1 相对 R0 的平均增益 |
| `context_delta_bytes`、`asset_delta` | 两次外部指令的渲染字节数差和资产数差 |
| `regressed`、`critical_regressions` | R1 得分严格下降的任务数及其中的关键任务数 |
| `items` | 两侧各任务的 R0 和 R1 得分、关键标记及 R1 差值 |

在随附的合成案例中，第四代与第六代对比，平均变化约为 +0.069，28 项改善，2 项下降。飞轮力矩衰减从 0.84 降至 0.72。该任务对比第五代时参照分为 0.92。选择参照版本会改变差值。

Python 入口为 `outerloop.experiment_compare.compare_experiments(left, right, left_index=4, right_index=6)`。传入两份由 `analyze_series_trends` 重新核验的报告。函数不能替代对原始目录的核验。输出的 `independent_replicates` 始终为 false。不能用代次数或任务数扩大独立重复的样本量。

## 独立重复实验

只在实验设计已明确、真实评测条件具备且运行之间相互独立时使用。使用同一份事先冻结的候选包作为全部试验的输入，保留原始元数据。重新生成提案可能改变来源记录与整树摘要，即使渲染内容相同也不满足同一冻结包条件。

研究方案必须在运行前确定并由独立渠道保存原始文件的 SHA-256。以下是字段示例，替换所有示意值后再锁定方案。

```json
{
  "schema_version": 1,
  "protocol_id": "retention-study-v1",
  "design": "independent_real_runs",
  "series_ids": ["run-a", "run-b", "run-c"],
  "provenance": {
    "task_fingerprint": "<固定任务指纹>",
    "task_revision": "<任务版本>",
    "scorer_revision": "<评分器版本>",
    "model_spec": "<模型标识>",
    "run_config_sha256": "<运行配置摘要>"
  },
  "tree_sha256": "<完整冻结包摘要>",
  "context_sha256": "<实际渲染的 R1 指令摘要>",
  "r0_instructions_sha256": "<R0 指令摘要>",
  "items": {"task-01": true, "task-02": false}
}
```

- `series_ids` 填写 2 至 100 个独立根目录的末级名称，使用字母或数字开头，其后允许字母、数字、点、下划线和连字符，最长 64 个字符，不允许仅大小写不同的名称。每个目录都应含 `generation-001`。所有已声明的目录必须各提供一次。
- `items` 列出完整的任务编号和布尔型关键标记，摘要使用 64 位小写十六进制。R0 与 R1 需要独立的会话编号。每个系列应保留对应 R0 会话独立生成的证据快照和排除 gold 的声明。
- 每个系列固定只取第一代。后续代次不参与检验。不能从每个实验中挑选表现最好的一代。若有首代失败，保留失败记录，不可删减已声明的样本。
- 合成工作台案例、MockLLM 和带有明确模拟标识的输入不适用。模型标识与摘要检查无法证明服务端真实执行，也无法证明统计独立性或方案锁定时间。请另行检查真实模型日志、抽样方案、未复用缓存记录以及独立保存的授权与审计证据。

```bash
outerloop experiment-replicate \
  --series studies/run-a studies/run-b studies/run-c \
  --protocol approved/study.json \
  --expected-protocol-sha256 "$APPROVED_PROTOCOL_SHA256" \
  --output reviews/replication.json
```

结果按方案顺序列出各次 R1 相对同次 R0 的平均差值。统计模块对各次运行等权，使用种子 0、10,000 次自助重采样计算 95% 百分位区间，使用 20,000 次随机符号翻转检验平均增益是否大于 0。小样本下置信区间与尾概率的解释需要谨慎。这里的统计输出只用于分析，不能替代质量与安全门槛。

两个命令都需要输入目录之外的新输出路径，研究方案也要与实验目录分开。退出码 0 表示报告成功生成。退出码 3 表示输入核验、配对或文件操作失败。结果可能包含任务编号与得分，应与候选生成环境隔离。
