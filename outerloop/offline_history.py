"""Six synthetic generations. No provider, Docker daemon or real approval is involved."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.resources import files
from pathlib import Path

from outerloop import (
    ContentRegistry,
    EvidenceSnapshot,
    SandboxResult,
    compare_rows,
    evaluate_gate,
    load_evidence_snapshot,
    propose_content,
    run_campaign,
    run_evolution_series,
)
from outerloop.experience_compose import add_composed_content, compose_experience
from outerloop.identity import sha256_bytes
from outerloop.inspect_runtime import _experience_instructions

TASKS = (
    "飞轮力矩衰减",
    "载荷温度偏差",
    "星敏失锁",
    "陀螺漂移",
    "磁强计偏置",
    "太阳敏感器遮挡",
    "姿态估计跳变",
    "角速率异常",
    "目标指向误差",
    "飞轮转速饱和",
    "母线电压波动",
    "蓄电池低温",
    "太阳翼功率下降",
    "配电支路过流",
    "充电电流异常",
    "功放增益下降",
    "功放过温",
    "射频输出波动",
    "载荷供电中断",
    "成像时间偏移",
    "测控链路中断",
    "遥测丢帧",
    "时间戳错位",
    "指令回执缺失",
    "下传速率下降",
    "加热器持续工作",
    "散热器温升",
    "温度测点跳变",
    "工况切换误报",
    "多通道证据缺失",
)
LESSONS = (
    "先核对遥测时间戳和运行模式，再描述异常。",
    "标明异常的起止时刻与涉及的测点，区分缺帧和数值越界。",
    "候选诊断应同时列出支持证据与相反观测。",
    "对比指令、执行状态和响应，缺少任一项时标明证据缺口。",
    "给出能区分候选原因的复核步骤，保留尚未排除的解释。",
    "报告摘要按事件时间排序，注明需要补充的观测。",
)
MODEL = "mockllm/outerloop-demo"
LESSON_POLICY = "lesson_policy_v2.json"
BUDGET = 1536
BASE = "请根据遥测记录撰写诊断报告。"


def _scores(generation: int, instructions: str) -> dict:
    # Fixed evaluator fixture. No row, label or expected outcome enters the proposal prompt.
    rows = []
    for index, name in enumerate(TASKS):
        points = 56 + 2 * (index % 5)
        if generation:
            points += (5, 10, 14, 18, 22, 26)[generation - 1] + (index % 3) - 1
            if index == 0:
                points = (65, 71, 78, 84, 92, 72)[generation - 1]
            elif index == 1:
                points = (63, 68, 72, 81, 88, 76)[generation - 1]
        rows.append({"item_id": name, "score": points / 100, "critical": index in (0, 13, 20)})
    return {
        "items": rows,
        "model_spec": MODEL,
        "task_revision": "synthetic-telemetry-v1",
        "scorer_revision": "fixed-table-v1",
        "task_fingerprint": sha256_bytes(json.dumps(TASKS).encode()),
        "run_config_sha256": sha256_bytes(b"offline-history-fixture-v1"),
        "instructions_sha256": sha256_bytes(instructions.encode()),
    }


def _propose(index, parent, evidence, package):
    _, files, digest = load_evidence_snapshot(evidence, require_gold_excluded=True)
    current = {
        k.removeprefix("current_content/"): v
        for k, v in files.items()
        if k.startswith("current_content/")
    }

    def generator(prompt):
        if files["trace.txt"] not in prompt:
            raise ValueError("missing synthetic observation")
        contents = current or {"AGENTS.md": BASE}
        contents = contents | {f"experience/lesson-{index}.md": LESSONS[index - 1]}
        if index == 3:
            contents["experience/repeated.md"] = LESSONS[1]
        return json.dumps(
            {
                "assets": [
                    {
                        "path": path,
                        "content": text,
                        "asset_id": f"entry-{i}",
                        "kind": "instructions" if path == "AGENTS.md" else "experience",
                        "applicability": "synthetic-telemetry",
                    }
                    for i, (path, text) in enumerate(contents.items())
                ]
            },
            ensure_ascii=False,
        )

    propose_content(
        proposal_id=f"offline-demo-{index}",
        version=f"v{index}",
        parent_version=parent,
        evidence_dir=evidence,
        destination=package,
        generator=generator,
        current_content=current,
    )
    (package / "metadata").mkdir()
    (package / "proposal.json").rename(package / "metadata/proposal.json")
    return SandboxResult(
        image="sha256:" + sha256_bytes(b"offline-demo-no-container"),
        exit_code=0,
        timed_out=False,
        stdout="",
        stderr="",
        evidence_tree_sha256=digest,
        duration_seconds=0.0,
    )


def build_demo(
    output: Path,
    *,
    generations: int = 6,
    historical_limit: float = 0.25,
    pause_final: bool = False,
    max_context_bytes: int = BUDGET,
    progress=None,
):
    """Never accept an existing directory or a caller's registry."""
    if type(generations) is not int or not 2 <= generations <= len(LESSONS):
        raise ValueError("select two to six synthetic generations")
    if type(historical_limit) not in (int, float) or not 0 <= historical_limit <= 1:
        raise ValueError("invalid historical limit")
    if type(max_context_bytes) is not int or max_context_bytes < 1:
        raise ValueError("invalid byte budget")
    output.mkdir(parents=True, exist_ok=False)
    source = output / "synthetic-observations"
    source.mkdir()
    policy = files("outerloop").joinpath(LESSON_POLICY).read_bytes()
    previous = []

    def stage(index, phase):
        if progress is not None:
            progress(index, phase)

    def runner(index, parent, root):
        stage(index, "baseline")

        def evidence_builder(src, destination, r0):
            stage(index, "evidence")
            snapshot = EvidenceSnapshot(src, destination)
            snapshot.add_text("trace.txt", f"合成记录 {index}，请复核报告的证据完整性。")
            if previous:
                draft = output / "compositions" / f"for-v{index}"
                compose_experience(previous, output=draft, max_context_bytes=max_context_bytes)
                add_composed_content(
                    snapshot,
                    draft,
                    expected_parent_version=parent,
                    expected_plan_sha256=sha256_bytes((draft / "plan.json").read_bytes()),
                )
            return snapshot.freeze(
                source_run_id=r0.session_id, task_revision=r0.task_revision, gold_excluded=True
            )

        def researcher(evidence, package):
            stage(index, "proposal")
            return _propose(index, parent, evidence, package)

        def candidate(session, package, logs):
            stage(index, "candidate")
            return _scores(index, _experience_instructions(package))

        campaign = run_campaign(
            root,
            source_run=source,
            r0_runner=lambda *_: _scores(0, BASE),
            evidence_builder=evidence_builder,
            researcher=researcher,
            r1_runner=candidate,
            max_context_bytes=max_context_bytes,
            lesson_policy=policy,
        )
        stage(index, "gate")
        previous.append(root)
        return campaign

    # The simulated flags and records below are confined to this new demo directory.
    result = run_evolution_series(
        output / "series",
        registry=ContentRegistry(output / "synthetic-registry"),
        campaign_runner=runner,
        gate_evaluator=lambda state: evaluate_gate(
            compare_rows(state.r1.items, state.r0.items), safety_passed=True, human_approved=True
        ),
        approval_provider=lambda i, *_: (
            None if pause_final and i == generations else f"synthetic-fixture-only-v{i}"
        ),
        max_generations=generations,
        max_historical_regression_fraction=historical_limit,
    )
    stage(len(previous), "verified")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new demonstration directory")
    args = parser.parse_args()
    try:
        series = build_demo(args.output)
    except (ValueError, OSError, TypeError) as exc:
        print(f"offline demo failed: {exc}", file=sys.stderr)
        return 3
    for row in series.generations:
        scores = row["paired_report"]
        print(
            f"{row['candidate_version']} R0={scores['mean_without']:.3f} "
            f"R1={scores['mean_with']:.3f} {row['status']}"
        )
    print(f"synthetic_only active={series.active_version} reason={series.stopped_reason}")
    return (
        0
        if (
            series.active_version == "v5"
            and series.stopped_reason == "generation_6_historical_gate_rejected"
        )
        else 3
    )


if __name__ == "__main__":
    raise SystemExit(main())
