"""Inspect MockLLM campaign wired through the one-shot OuterLoop state machine."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput, get_model
from inspect_ai.scorer import match
from inspect_ai.solver import generate

from outerloop import EvidenceSnapshot, SandboxResult, make_inspect_runners, run_campaign
from outerloop.identity import tree_digest
from outerloop.inspect_ai import with_external_instructions


def task_factory(instructions: str) -> Task:
    model = get_model(
        "mockllm/model",
        memoize=False,
        custom_outputs=[
            ModelOutput.from_content(model="mockllm/model", content="PASS")
        ],
    )
    return Task(
        dataset=[Sample(input="Return exactly PASS.", target="PASS", id="case-001")],
        solver=with_external_instructions(generate(), instructions),
        scorer=match(),
        model=model,
    )


def task_fingerprint(task: Task) -> str:
    samples = [
        {"id": sample.id, "input": sample.input, "target": sample.target}
        for sample in task.dataset
    ]
    return hashlib.sha256(
        json.dumps(
            {"samples": samples, "scorer_revision": "inspect-match-v1"},
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()


def main() -> None:
    with TemporaryDirectory(prefix="outerloop-inspect-campaign-") as temporary:
        root = Path(temporary)
        source_run = root / "source-run"
        source_run.mkdir()
        (source_run / "trace.txt").write_text(
            "The prior agent skipped preflight.", encoding="utf-8"
        )
        r0_runner, r1_runner = make_inspect_runners(
            model=None,
            task_factory=task_factory,
            task_fingerprint=task_fingerprint,
            baseline_instructions="Baseline: answer the user accurately.",
            task_revision="inspect-mock-task-v1",
            scorer_revision="inspect-match-v1",
            run_kwargs={"display": "none"},
        )

        def evidence_builder(source, destination, r0):
            snapshot = EvidenceSnapshot(source, destination)
            snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
            return snapshot.freeze(
                source_run_id=r0.session_id,
                task_revision="inspect-mock-task-v1",
                gold_excluded=True,
            )

        def researcher(evidence_dir, experience_dir):
            experience_dir.mkdir()
            (experience_dir / "CLAUDE.md").write_text(
                "Before answering, verify the required preflight evidence.",
                encoding="utf-8",
            )
            return SandboxResult(
                image="sha256:" + "c" * 64,
                exit_code=0,
                timed_out=False,
                stdout="mock researcher complete",
                stderr="",
                evidence_tree_sha256=tree_digest(evidence_dir),
                duration_seconds=0.01,
            )

        state = run_campaign(
            root / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=evidence_builder,
            researcher=researcher,
            r1_runner=r1_runner,
        )
        if state.status != "completed" or state.paired_report["n_pairs"] != 1:
            raise RuntimeError(f"Inspect full campaign failed: {state.as_dict()!r}")
        if state.r0.task_fingerprint != state.r1.task_fingerprint:
            raise RuntimeError("R0/R1 task fingerprints differ")
        if state.r0.task_revision != state.r1.task_revision:
            raise RuntimeError("R0/R1 task revisions differ")
        if state.r0.model_spec != state.r1.model_spec:
            raise RuntimeError("R0/R1 model specifications differ")
        if state.r0.run_config_sha256 != state.r1.run_config_sha256:
            raise RuntimeError("R0/R1 sampling configurations differ")
        if state.r0.instructions_sha256 == state.r1.instructions_sha256:
            raise RuntimeError("R1 did not receive a distinct frozen instruction revision")
        print("Inspect MockLLM full R0/evidence/freeze/fresh-R1 campaign PASS")


if __name__ == "__main__":
    main()
