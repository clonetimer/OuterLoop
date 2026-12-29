"""A passive print snapshot of a freshly verified workspace view and optional comparison."""

from __future__ import annotations

import re
from html import escape
from importlib.resources import files
from string import Template

from .offline_history import MODEL

_STATUS = {
    "promoted": "已激活",
    "awaiting_human_approval": "待人工审批",
    "rejected": "已拦截",
}
# Free-form audit notes, host names, attachment directory names, provider settings
# and raw model output are deliberately absent. Keep only short public labels.
_SENSITIVE = re.compile(
    r"[/\\]|(?<![A-Za-z])sk[-_]|api[-_ ]?key|token\b|bearer\b|secret|password|密钥|口令|"
    r"gh[pousr]_|github_pat_|AKIA[A-Z0-9]{16}|[A-Za-z0-9]{32,}",
    re.IGNORECASE,
)


def _label(value: str) -> str:
    if not value or not value.isprintable() or len(value) > 120 or _SENSITIVE.search(value):
        return "标识已隐藏"
    return escape(value)


def _diff(value: float | None) -> str:
    if value is None:
        return "—"
    tone = "loss" if value < 0 else "gain" if value > 0 else ""
    number = f"{value:+.3f}".replace("-", "−") if value else "0.000"
    return f'<span class="{tone}">{number}</span>'


def _table(headers, rows) -> str:
    head = "".join(f'<th scope="col">{label}</th>' for label in headers)
    cells = "".join("<tr><td>" + "</td><td>".join(row) + "</td></tr>" for row in rows)
    return (
        '<div class="scroll"><table><thead><tr>'
        f"{head}</tr></thead><tbody>{cells}</tbody></table></div>"
    )


def _registry(run: dict) -> tuple[str, str]:
    """Describe the registry at export, independently of the frozen verdict."""
    if run["readonly"]:
        return "只读接入", "未接入外部版本库，当前生效版本及后续审批情况未知。"
    active = _label(run["active"])
    if run["pending"]:
        state = f"{_label(run['pending'])} 等待审核"
    elif run["history"][-1]["action"] == "rollback":
        state = f"已回滚至 {active}"
    elif not run["history"][-1]["fixture"]:
        state = f"已手动激活 {active}"
    else:
        state = "保留原生效版本"
    available = "、".join(map(_label, run["rollback"]))
    targets = f"可回滚至 {available}" if available else "无可回滚版本"
    return state, f"当前生效 {active}　·　{targets}"


def _manual_history(run: dict) -> str:
    steps = [
        ("激活 " if event["action"] == "activate" else "回滚至 ") + _label(event["version"])
        for event in run["history"]
        if not event["fixture"]
    ]
    if not steps:
        return ""
    return "<p>实验结束后的手动操作　" + " → ".join(steps) + "</p>"


def _verdict(run: dict, g: dict) -> tuple[str, str]:
    decision = g.get("decision")
    if not decision:
        return "未记录", "仅复核评分变化。请从原实验核查发布条件与人工审批记录。"
    status = _STATUS[decision["status"]]
    reasons = []
    if not decision["release_gate_passed"]:
        reasons.append("发布条件未通过")
    if "historical_critical_regression" in decision["historical_reasons"]:
        reasons.append("出现关键任务退化")
    if "historical_regression_fraction_exceeded" in decision["historical_reasons"]:
        reasons.append("历史退化比例超限")
    if reasons:
        action = "、".join(reasons) + "。请核对发布检查记录与冻结指令，修订后另建实验复测。"
    elif run["readonly"]:
        action = "此处保留原实验判定。需在原版本库核对后续操作。"
    elif run["pending"]:
        action = "请复核下方关键任务与证据，确认无误后再到工作台审批。"
    elif run["history"][-1]["action"] == "rollback":
        action = "回滚已生效。重新评测需另建实验，原审批不能复用。"
    else:
        action = "演示版本已切换。请将当前版本与末代记录一并归档。"
    return status, action


def _trend(generations: list) -> str:
    rows = []
    for g in generations:
        status = _STATUS[g["decision"]["status"]] if "decision" in g else "未记录"
        width = 100 * g["r1_mean"]
        rows.append(
            [
                _label(g["version"]),
                f"{g['r0_mean']:.3f}",
                f'<i aria-hidden="true" style="width:{width:.2f}%"></i>{g["r1_mean"]:.3f}',
                _diff(g["mean_delta"]),
                _diff(g["delta_vs_parent"]),
                f"{g['regressed_vs_best']:d} / {g['critical_regressions_vs_best']:d}",
                f"{g['context_bytes']:,}",
                status,
            ]
        )
    return _table(
        ["版本", "基线 R0", "候选 R1", "R1 − R0", "较上代", "退化 / 关键", "字节", "原始判定"],
        rows,
    )


def _items(items: list, *, cross: bool) -> str:
    key = "delta" if cross else "delta_vs_best"
    selected = [r for r in items if r["critical"] or r[key] < 0 or (not cross and r["delta"] < 0)]
    if not selected:
        return "<p>本次对照中无退化项或标记为关键的任务。</p>"
    rows = []
    for r in sorted(selected, key=lambda x: (x[key], not x["critical"], x["item_id"])):
        row = [_label(r["item_id"]), "关键" if r["critical"] else "常规"]
        if cross:
            row.extend([f"{r['left']:.3f}", f"{r['right']:.3f}", _diff(r["delta"])])
        else:
            row.extend(
                [
                    f"{r['r0']:.3f}",
                    f"{r['r1']:.3f}",
                    _diff(r["delta"]),
                    f"{r['best_score']:.3f} · {_label(r['best_version'])}",
                    _diff(r["delta_vs_best"]),
                ]
            )
        rows.append(row)
    headers = (
        ["参照 R1", "本次 R1", "得分差"]
        if cross
        else ["基线 R0", "候选 R1", "R1 − R0", "历史最佳", "较最佳"]
    )
    return _table(["任务", "类型", *headers], rows)


def _cross(trend: dict, result: dict) -> str:
    left, right = result["left"], result["right"]
    idx = right["index"]
    if (
        result["analysis"] != "cross_experiment_descriptive"
        or result["direction"] != "right-left"
        or result["independent_replicates"] is not False
        or result["n_pairs"] != trend["n_pairs"]
        or type(left["index"]) is not int
        or type(idx) is not int
        or not 1 <= idx <= len(trend["generations"])
        or right["state_sha256"] != trend["generations"][idx - 1]["state_sha256"]
    ):
        raise ValueError("comparison does not describe this experiment")
    return f"""
    <section class="cross">
      <h2>跨实验对比</h2>
      <p>本实验第 {idx} 代（{_label(right["version"])}）减去参照实验第 {left["index"]} 代（{_label(left["version"])}）。
      下表仅列退化项与关键任务，选定代次的得分差不改变原始判定。</p>
      <div class="pair"><strong>{left["r1_mean"]:.3f} → {right["r1_mean"]:.3f}
     　{_diff(result["mean_delta"])}</strong>
      <span>{result["improved"]:d} 项改善　{result["unchanged"]:d} 项持平　{result["regressed"]:d} 项退化，其中
      {result["critical_regressions"]:d} 项关键</span></div>
      {_items(result["items"], cross=True)}
    </section>"""


def _evidence(run: dict, g: dict, comparison: dict | None) -> str:
    trend = run["trend"]
    pairs = [
        ("任务指纹", trend["provenance"]["task_fingerprint"]),
        ("运行配置", trend["provenance"]["run_config_sha256"]),
        ("系列记录", trend.get("series", {}).get("state_sha256")),
        ("工作台版本记录", run["revision"]),
        ("末代记录", g["state_sha256"]),
        ("末代证据目录", g["evidence_tree_sha256"]),
        ("末代冻结内容", g["tree_sha256"]),
        ("基线指令", g["r0_instructions_sha256"]),
        ("末代候选指令", g["context_sha256"]),
        ("末代经验规则", g.get("lesson_policy_sha256")),
    ]
    if comparison:
        pairs.append(("参照实验所选代", comparison["left"]["state_sha256"]))
        if comparison["right"]["index"] != g["index"]:
            pairs.append(("本实验所选代", comparison["right"]["state_sha256"]))
    rows = []
    for label, value in pairs:
        if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value):
            rows.append(f"<div><dt>{label}</dt><dd><code>{value}</code></dd></div>")
    return "<dl>" + "".join(rows) + "</dl>"


def render_evaluation_report(run: dict, comparison: dict | None = None) -> str:
    """Render verified Workspace.view and optional comparative results, never raw submissions."""
    trend = run["trend"]
    if (
        trend["analysis"] != "sequential_descriptive"
        or trend["independent_replicates"] is not False
    ):
        raise ValueError("expected a verified sequential series")
    generations = trend["generations"]
    g = generations[-1]
    decision = g.get("decision")
    n, count = trend["n_pairs"], g["regressed_vs_best"]
    status, action = _verdict(run, g)
    registry, active = _registry(run)
    limit = (
        f"退化比例上限 {decision['max_historical_regression_fraction']:.2%}，关键任务不得退化。"
        if decision
        else "历史保护条件未记录。"
    )
    scope = (
        "合成遥测演练。固定分数只用于验证流程，无法评估真实模型收益。"
        if trend["provenance"]["model_spec"] == MODEL
        else "只读实验。此报告不验证模型服务、评测环境或审批人身份。"
    )
    rules = (
        f"末代命中 {g['lesson_rules']:d} 条已登记的经验规则。"
        if "lesson_rules" in g
        else "经验检查未记录。"
    )
    tokens = (
        f"末代外部指令使用 {g['context_tokens']:,} Token，预留后剩余 {g['remaining_tokens']:,} Token。"
        if "context_tokens" in g
        else "末代外部指令的 Token 用量未记录。"
    )
    changed = (
        "基线指令在代次间发生变化，请结合原始记录解释得分差。"
        if any(x["baseline_changed"] for x in generations)
        else ""
    )
    cross = _cross(trend, comparison) if comparison is not None else ""
    template = files("outerloop").joinpath("evaluation_report.html").read_text(encoding="utf-8")
    return Template(template).substitute(
        name="外部实验" if run["readonly"] else _label(run["name"]),
        identity=_label(run["id"]),
        size=len(generations),
        pairs=f"{n:d}",
        version=_label(g["version"]),
        state=status,
        warning={"已拦截": "warning", "未记录": "neutral"}.get(status, ""),
        history=_manual_history(run),
        registry=registry,
        active=active,
        action=action,
        r1=f"{g['r1_mean']:.3f}",
        delta=_diff(g["mean_delta"]),
        declines=f"{count:d}",
        fraction=f"{count / n:.2%}",
        critical=f"{g['critical_regressions_vs_best']:d}",
        limit=limit,
        changed=changed,
        scope=scope,
        coverage=rules + tokens,
        trend=_trend(generations),
        items=_items(g["items"], cross=False),
        cross=cross,
        evidence=_evidence(run, g, comparison),
    )
