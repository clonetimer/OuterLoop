# OuterLoop 工作台 R1.2 离线工程验收记录

2026 年 12 月 29 日，代码基线 [17dc4ff](https://github.com/clonetimer/OuterLoop/commit/17dc4ff08b57ac8ea89dbb586d8f9ba0276124da) 通过离线工程验收。该记录用于核对源码、运行方式和验证范围。正式 Beta 验收仍需真实模型及独立用户的证据。

## 复核入口

在仓库根目录安装基础包并启动工作台。需要 Python 3.10 或更高版本。

```bash
python -m pip install .
outerloop workbench
```

已有便携包时，完整解压后在 Windows 双击 `start.cmd`，在 Linux 运行 `sh start.sh`。从首页选择“开始引导演练”。服务仅监听本机，启动窗口中的会话地址请勿分享。操作步骤见[工作台指南](WORKBENCH.md)。

## 可复现的结果

| 验收项 | 结果 | 复核方法 |
| --- | --- | --- |
| 代码与测试 | Python 3.10、3.11、3.12、3.13 各通过 831 项测试，推送和 PR 各 9 个任务通过 | [CI #901](https://github.com/clonetimer/OuterLoop/actions/runs/52453155524) 和 [CI #902](https://github.com/clonetimer/OuterLoop/actions/runs/52453160280) |
| 安装与打包 | Windows 和 Linux 的干净安装、启动脚本、便携包接口均通过，两端压缩包逐字节一致 | [安装与打包验收](BETA_ACCEPTANCE.md) |
| 经验修订 | 新实验用 v2 逐句检查，旧草案按原策略重放。待审草案单独存放，不会改写原始分数或自动激活 | [规则边界](LESSON_REVIEW.md)与[草案复核](LESSON_DRAFT.md) |
| 恢复与隔离 | 本地 Linux 连续完成 30 组两代合成实验。跨平台 CI 各运行 3 组，另验证并发写入拒绝、进程中断和模拟存储故障。Docker 验证进程数达到上限后可恢复 | [工作台恢复](RESILIENCE.md)与[容器测试](SANDBOX_RECOVERY.md) |
| 浏览器流程 | Linux Chrome 验证审批、回滚、修订、关键退化拦截、报告导出和手机宽度下恢复演练 | [综合评估报告](EVALUATION_REPORT.md) |

便携包 `OuterLoop-Workbench-R1.2.zip` 与上述 CI 中的 `workbench.zip` 内容相同。其 SHA-256 为 `7647ca418eccdfad715160815ba0be10d503619602aebcb2d5fbf4bd87ccfb09`。该摘要只适用于这份便携包。

## 如何解释合成结果

[四代与六代实验](EXPERIMENT_COMPARE.md)的 30 个配对任务中，28 项改善，2 项退化，均分变化为 +0.069。飞轮力矩衰减从第四代的 0.840 降至第六代的 0.720。按历史最佳 0.920 计算，下降幅度为 0.200。历史保护拦截第六代，保留第五代。该案例验证了拦截逻辑，不能据此判断真实模型效果。

## Beta 尚需补齐的证据

1. 在评测主机完成[模型配置预检](PROVIDER_PREFLIGHT.md)后，核对真实服务、模型标识、分词器和实际 Token 用量。
2. 固定任务、评分器、配置及候选内容，完成真实 R0/R1 配对评测，按预先确定的方案进行[独立重复实验](EXPERIMENT_COMPARE.md)。连续代次不能代替独立实验。
3. 由独立操作者复核演练、异常处理和报告，保留反馈。补测复合指令和条件表达，确认人工审核后的草案如何进入新实验。
4. 按[阶段计划](ROADMAP.md#alpha-closeout-and-beta-preparation-r1)分别核验外部环境、证据保管及上线审批。源码合并不授予候选激活或生产发布权限。
