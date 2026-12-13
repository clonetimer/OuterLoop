# outer_loop_evolve

本地外环更新框架。把一次（或一组）研发/实验的失败与成功轨迹，蒸馏成一份**只读文本经验包**，注入下一轮**从头开始**的同类任务，并用**配对对照**验证它是否真的带来提升。

施工来源：`D:/Project/kb/entries/tech-route-skills-evolve-outer-loop-2026-12-13.md`（基于 Hypervolve `rsi-compass` 的一手文档与源码）。本仓库不含上游代码，只按蓝图重写领域无关部分。

## 0. 地基与非目标

**唯一差别**：`R′ = Evolve(R, D, E; B_evo)` 里 R′ 与 R 的不同，只是开工时手边多了一份经验包。模型权重 `M_R` 与 harness 代码 `H_R` **全部不动**。任何实现若改了权重或工具代码，就已偏离本方法。

非目标（写进约束，防止自作主张）：
- 不做端到端 judge 计分；evolution 任务 `verifier.disable = True`。
- 不证明经验质量。静态检查**不证明**跨任务分数提升，只有阶段 D 的配对对照能给点估计，单对结果也不足以断言稳定改善。
- 不训练、不微调、不更新权重；不做在线/持续学习的参数更新。

## 1. 数据流

```
源 run（已完成、已完整评分）
   │  选证据：只挑显式允许的文件，排除审计/目标集/权重/其他系统材料
   ▼
EvidenceSnapshot ──freeze()──▶ 只读证据目录 + evidence.json（hash 清单）
   │  以只读 bind 挂进隔离环境
   ▼
build_evolution_task ──▶ no-network / 4CPU / 16GiB / 0GPU / verifier 关闭
   │  受限 model relay：单一冻结模型、路径白名单、禁 web/MCP 工具
   ▼
研究 agent 读证据 → 复盘（分错误类型、区分观察与假设）→ 写经验包
   │  收尾钩子先杀容器内后台写进程（仅 Linux 容器）
   ▼
freeze_experience ──▶ SHA-256 冻结的只读包（≤200 文件 / ≤32MiB）
   │  注入 R1（全新 job / 容器 / 输出目录 / 会话，M_R 与 H_R 不变）
   ▼
R1 跑同一任务定义 → 与 R0 配对对照（逐行报告，不挑最好一次）
```

## 2. 架构边界

```
infra/agent_runtime.py          ExperienceSpec / tree_digest / write_identity
evolution/skills_evolve/        共享方法：领域无关，不含任务词汇
  evidence.py                   选证据、脱敏、限额、哈希、冻结
  runtime.py                    任务构造 / job 配置 / 经验包冻结
  model_relay.py                受限模型通道守卫
  isolation.py                  四隔离不变量校验 [待定：本地等价重写]
  finish_research.py            容器内收尾（拒绝在宿主机运行）
campaigns/demo/                 campaign 策略：证据白名单 / 反馈格式 / 编排
tools/verify_pair.py            配对逐行报告
examples/run_demo.py            端到端演示（确定性 stub，不调真模型）
```

依赖方向铁律：`evolution` 可调用 `infra`；`infra` 不得反向 import `evolution`。共享层不得 import campaign 或任何任务资产，也不得认识 accuracy / 数据集名 / audit / judge 等概念——测试 `shared_layer_has_no_task_vocabulary` 用 AST 扫描强制这一点。哪些文件类型、反馈格式、源/目标边界、哪些结果可参与学习，全部由 campaign 显式决定，**没有隐式默认值**。

## 3. 关键接口

```python
EvidenceSnapshot(source, destination, *, secrets=(), max_file=2MiB, max_total=32MiB)
  .copy(source_file, relative, required=False) -> str | None
  .add_text(relative, text, required=False) -> bool
  .omit(relative)
  .freeze(**metadata) -> {"tree_sha256", "files", "omitted", ...}

build_evolution_task(folder, image, seconds, *, guidance, instruction_file="CLAUDE.md")
evolution_job_config(task, evidence, agent, job_name, root, seconds, gateway_mount=None) -> dict
freeze_experience(source, destination) -> {"path", "tree_sha256", "files", "bytes"}

validate_request(*, path, body, model_name, codex) -> (status, reason)
require_isolation(job, task_toml) -> None
require_collection(collection_path) -> dict
analyze(with_rows, without_rows) -> dict
```

## 4. 硬约束（不是约定，是代码抛错）

| 约束 | 落点 |
|---|---|
| 路径须 `relative_to(root)`、无 `..`、resolve 后仍在 root 内、路径上任一级不是 symlink | `within_root` |
| 输出路径拒绝对路径、`..`、`.`、`evidence.json` 保留名、重复路径 | `EvidenceSnapshot._relative` |
| 非文本/超限：`required=True` 直接抛，否则记入 `omitted` 返回 `None`/`False` | `copy` / `add_text` |
| 密钥脱敏；metadata 不得覆盖 `files/omitted/tree_sha256` | `add_text` / `freeze` |
| 冻结后递归 `chmod` 只读；返回的 `tree_sha256` 来自冻结后的真实目录 | `freeze` |
| 镜像必须 digest pin（`[^\s]+@sha256:[0-9a-f]{64}`）；`instruction_file` 仅 `CLAUDE.md`/`AGENTS.md`；`guidance` 非空 | `build_evolution_task` |
| 经验包 ≤200 文件 / ≤32MiB、拒 symlink 与二进制、copytree 前后同 hash 复验 | `ExperienceSpec.verify` / `freeze_experience` |
| 单一冻结模型出口；路径白名单；web/MCP 工具 403；错误模型名 403；不记录 auth 与 body | `model_relay` |
| 仅 `collection.json.completed=true` 才允许冻结；失败/中断不自动给新预算 | `require_collection` |
| R1 全新会话 ID，不携带源 run 的 checkpoint / workspace / session | `new_session` / demo |
| 收尾脚本非容器环境拒绝运行；先 SIGTERM 睡 2s 再 SIGKILL；receipt 在冻结包之外 | `finish_research` / demo |
| 配对逐行报告全部重复；单对不被表述为稳定提升 | `verify_pair` |

## 5. 运行

```bash
python tests/run_all.py        # 17/17，零依赖
python examples/run_demo.py    # 端到端演示
python tools/verify_pair.py examples/demo_run/paired
```

端到端输出（确定性 stub）：

```
feedback: n=4 accuracy=0.5
evidence tree: d7253f7b79d...
evidence omitted: ['audit\\report.json']
audit excluded: True
isolation invariants: OK
frozen experience: e370c39d8a...
sessions: R0=... R1=...
fresh session: True
paired delta: +0.250 over 4 items
A single paired run is a point estimate, not evidence of stable improvement.
```

注意：这里所谓的"提升"由确定性 stub 产生，**不证明任何经验质量**；它只验证管道和闸门接对了。

## 6. 交付边界（honesty-first）

| 标注 | 内容 |
|---|---|
| **[一手]** | 接口签名、目录契约、限额、prompt 骨架、反模式清单，逐条来自蓝图标注的一手文档与源码 |
| **[适配]** | `campaigns/demo/` 的反馈格式与证据白名单是演示策略，不是上游功能；PHM 迁移需另写自己的 campaign |
| **[待定]** | 本地无 Harbor/Docker，`isolation.py` 校验的是**契约数据**而非真实容器状态。真容器运行时可另加探针，但四项不变量（断网/无 GPU/只读证据/单一模型出口）不可妥协 |
| **[未做]** | 真实研究模型调用、CLI 预缓存上传、Unix socket 实转发、R0/R1 真实重跑、重复实验的 DiD 分析 |
| **[不承诺]** | 经验包一定提升分数；静态检查不证明经验质量或跨任务提升 |

反模式（已编码防住或明确声明）：
- 审计结论不喂给 evolution（`evidence.json` 恒记 `audit: None`）。
- 目标集材料/结果不进 evidence；其分数不用于生成或选包。
- 测试题、答案、逐题预测、原始分不写进经验包。
- 只凭错答反推原因——区分 observation 与 hypothesis。
- 证据缺文件就静默采样或编建议——`required=True` 直接抛。
- 非 digest pin 镜像、改过就复用的证据目录——拒绝。
- 在宿主机跑 `finish_research`——脚本自身拒绝。
- 重复实验挑最好一次报——逐行报告。
- 把经验 commit 成硬编码策略代码——本框架只产文本包，不改权重与 harness。

## 7. 测试覆盖（蓝图 §8 验收清单）

- [x] 证据快照：symlink 逃逸 / 绝对路径 / 重复 / 超限 / 非文本 / 脱敏 / metadata 覆盖防护
- [x] 证据冻结后只读，`evidence.json` hash 与实际一致
- [x] 经验包：≤200 文件 / ≤32MiB / 无 symlink / 无二进制 / 前后 hash 一致
- [x] 容器：task.toml 的 no-network / gpus=0 / cpus=4 / 只读证据 / digest pin（契约级，非运行时）
- [x] model relay：非白名单路径 403 / 错误模型名 403 / web-MCP 工具 403 / 头剥离
- [x] 收尾：非容器环境拒绝运行；receipt 在冻结包之外
- [x] 编排：仅 `completed=true` 才冻结；R1 全新会话
- [x] 验证：配对逐行报告；单对不表述为稳定提升
- [x] 共享层零任务词汇（AST 扫描）

未验收（需要真容器/真模型）：Docker 探针、mock relay 实转发、后台写进程真实终止。这三项在蓝图里是阶段 B 的运行时验收，本地按 `[待定]` 降级为契约校验。
