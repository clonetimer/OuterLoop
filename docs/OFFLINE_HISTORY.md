# 六代离线演示：均分上升，关键任务却退化

这个案例用 30 个虚构的卫星遥测诊断任务演示历史回退检查。所有分数、审批标记、安全检查结果和沙箱回执都来自本地演示数据。脚本不调用外部模型、不启动 Docker，也不访问既有版本库。结果仅用于验证程序行为。

## 运行

在仓库根目录安装基础包，然后指定一个尚不存在的演示目录。以下命令使用 Bash。

```bash
python -m pip install -e .
python examples/offline_history.py --output demo-history
outerloop series-trends \
  --campaigns demo-history/series/generation-00{1..6} \
  --series-state demo-history/series/series-state.json \
  --output demo-history/trends.json \
  --html demo-history/trends.html
```

在不支持花括号展开的终端中，请依次列出 `generation-001` 至 `generation-006` 六个目录。重复执行时应换一个新目录，脚本拒绝覆盖已有结果。演示命令退出码 0 表示成功复现第六代被拦截的场景。

## 阅读结果

用浏览器打开 `demo-history/trends.html` 查看离线交互报告。需要逐项核对时可读取 `demo-history/trends.json`。

各代使用相同的 30 个样本、固定评分表和 R0 基线。模型标识为 `mockllm/outerloop-demo`。下表中的得分保留三位小数。上下文长度按 Inspect 实际渲染后的 UTF-8 字节数计算，包含标题和分隔符。每次 R1 执行前均检查 1,536 字节的上限。

| 版本 | R0 均分 | R1 均分 | 外部指令字节数 | 演示版本状态 |
| --- | ---: | ---: | ---: | --- |
| v1 | 0.600 | 0.652 | 304 | 已激活 |
| v2 | 0.600 | 0.702 | 430 | 已激活 |
| v3 | 0.600 | 0.743 | 661 | 已激活 |
| v4 | 0.600 | 0.785 | 661 | 已激活 |
| v5 | 0.600 | 0.828 | 784 | 保持激活 |
| v6 | 0.600 | 0.854 | 898 | 被历史检查拒绝 |

**为什么 v6 被拦截？** 每个样本的 v6 分数都高于当前 R0 基线，所以当代配对检查通过。与各样本历史最佳表现相比，飞轮力矩衰减从 0.92 降到 0.72，载荷温度偏差从 0.88 降到 0.76。回退比例为 2/30，低于 25% 的比例上限。飞轮力矩衰减属于关键任务，其退化单独触发 `historical_critical_regression`。v6 被登记但未激活，演示版本库保持 v5。

## 复核演化过程

- `series/series-state.json` 记录每代的当代判定和历史判定。在最后一代查看 `gate.passed`、`historical_gate.reasons` 和 `historical_gate.declines`。
- `series/generation-003/frozen_experience/` 保留 v3 的原始重复经验。`compositions/for-v4/plan.json` 记录去重决策。v4 增加了一条新经验，同时去掉了重复副本，所以字节数恰好与 v3 相同。
- 每代通过 `run_campaign` 生成独立会话、证据快照、候选内容和冻结目录。第二代起由 `compose_experience` 组合历史资产，再由 `add_composed_content` 将核验后的正文加入下一次证据快照。演示程序在本地自动读取计划摘要，实际审批需要独立确认摘要。
- `synthetic-registry/` 位于新建演示目录中，包含五条虚构的激活记录。每次执行产生新的会话标识和时间戳，预期得分及拦截原因保持一致。

固定分数由评测回调产生，候选生成回调只接收合成观测和所选外部内容。演示无法证明新增经验带来了模型能力提升。六代实验互相依赖，不能作为六次独立重复实验。
