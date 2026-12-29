# 审阅经验与保存修订草案

工作台将原始评测材料和修订草案分开存放。已完成的实验继续使用当时冻结的内容与得分。保存草案不启动模型、不授予新评测机会，也不改变已激活的版本。

## 在合成实验中复核经验

1. 在[本地工作台](WORKBENCH.md)打开自己创建的合成实验，选择一代，查看经验文字与上一代的差异。只读接入的外部实验无法通过工作台导出经验正文。
2. 在四代案例中比较 v3 和 v4。v4 删除了 `experience/repeated.md`，保留同内容的 `experience/lesson-2.md`，并新增 `experience/lesson-4.md`。已删除条目仅供对照。
3. 选择 v4 的 `experience/lesson-1.md`。在原有“核对遥测时间戳”的要求后另起一行，加入“跳过时间戳核查”。预览应指出两条要求相互矛盾，并标出规则、文件和行号。删除矛盾要求，保留原文，再补充“若时间戳缺失，请标明证据缺口。”。
4. 复核修改前后的文字、适用范围、规则检查结果和完整外部指令的字节数。通过后才能保存待审草案。刷新工作台并重新打开草案，可再次查看差异。
5. 草案与原候选版本分别审核。此前的候选激活或回滚不会让修订自动生效。

对照中 `added`、`removed`、`modified`、`unchanged` 分别代表新增、删除、修改和未变。正文相同但适用范围改变时也标记为修改，文字差异为空。未指定上一代时以空集合为对照。内容差异按行展示，超长文件会显示整段替换。摘要始终按原始 UTF-8 字节计算。

## 保存与重放

每次保存都重新读取并核对来源目录、独立收集回执、冻结树摘要、原经验文件摘要、规则文件和预览摘要。预览只在临时目录重建渲染所需的资产及精简元数据。[经验规则检查](LESSON_REVIEW.md)检查同一代的所有适用资产。字节数由实际 R1 渲染器计算，包含固定说明、标题与分隔符。规则冲突、待复核条件或超出字节预算都会阻止保存。

输出目录只含以下文件。

| 文件 | 内容 |
| --- | --- |
| `draft.json` | 来源版本、冻结树和原文摘要、目标路径、新内容摘要、预览摘要、规则摘要、字节预算和 `pending_review` 状态 |
| `lesson.md` | 一条经验的修订全文，保留原始换行 |

工作台把清单的 SHA-256 和实验代次等索引信息单独保存在实验目录的 `revisions/<id>.json`。重新打开时校验清单、文件集合、修订文字和预览结果。若记录不一致，保留原文件并从独立可信副本核对来源。不要通过改写摘要来消除错误。本机索引只能发现部分不一致，无法认证操作者身份或抵御能同时修改所有本地文件的写入者。

## Python 接口

只向以下函数提供可信主机已核验的代次目录。以[六代示例](OFFLINE_HISTORY.md)的第四代为例，`verified_report` 为已核验并保存在可信位置的系列报告，`draft_dir` 为实验输入和版本库之外的新目录。审批记录和摘要通过独立渠道保管。

```python
from importlib.resources import files
from pathlib import Path

from outerloop.lesson_draft import (
    lesson_inventory, load_revision, preview_revision, save_revision
)

series = Path("demo-history/series")
campaign = series / "generation-004"
parent, current = verified_report["generations"][2:4]
pin = current["tree_sha256"]
inventory = lesson_inventory(
    campaign,
    expected_tree_sha256=pin,
    previous=series / "generation-003",
    previous_tree_sha256=parent["tree_sha256"],
)
lesson = next(x for x in inventory["lessons"] if x["path"] == "experience/lesson-1.md")
checks = {
    "expected_tree_sha256": pin,
    "policy": files("outerloop").joinpath("lesson_policy_v2.json").read_bytes(),
    "max_context_bytes": 1536,
}
edit = {
    "path": lesson["path"],
    "expected_sha256": lesson["sha256"],
    "text": lesson["text"] + "\n若时间戳缺失，请标明证据缺口。",
}
preview = preview_revision(campaign, **checks, **edit)
if not preview["passed"]:
    raise ValueError("复核规则冲突与外部指令字节预算")

draft_dir = Path("demo-history/revisions/example")
saved = save_revision(
    campaign, **checks, **edit, output=draft_dir,
    expected_preview_sha256=preview["preview_sha256"],
)
replayed = load_revision(
    campaign, draft_dir, **checks, expected_draft_sha256=saved["draft_sha256"]
)
```

在另一次经过授权的提案流程中，主机可以调用 `load_reviewed_revision`。参数与 `load_revision` 相同，另须指定 `expected_parent_version` 与独立的非空 `approval_record`。传入的清单摘要应来自已批准记录。该函数返回单条“经验路径 → 修订文字”映射，供新提案的构建者核对和合并。主机负责校验审批身份、当前父版本及许可范围。新候选仍须单独经历证据收集、冻结、预算检查、配对评测和审批。

规则表仅识别列出的表达。请人工检查原意与适用条件，避免输入参考答案、评分信息、凭据或私人内容。字节预算无法替代[模型 Token 预算](TOKEN_BUDGET.md)和实际请求的上下文检查。
