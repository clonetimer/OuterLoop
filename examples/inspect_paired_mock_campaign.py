"""Offline R0/R1 campaign using Inspect's MockLLM (no provider credentials)."""

from pathlib import Path
from tempfile import TemporaryDirectory

from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.scorer import match
from inspect_ai.solver import generate

from outerloop.inspect_ai import with_external_instructions
from outerloop.inspect_campaign import run_paired_inspect


def task_factory(instructions: str) -> Task:
    return Task(
        dataset=[
            Sample(
                input="Reply with the configured mock response.",
                target="Default output from mockllm/model",
                id="paired-smoke-001",
            )
        ],
        solver=with_external_instructions(generate(), instructions),
        scorer=match(),
    )


def main() -> None:
    with TemporaryDirectory(prefix="outerloop-paired-") as temporary:
        output_dir = Path(temporary) / "campaign"
        result = run_paired_inspect(
            model="mockllm/model",
            task_factory=task_factory,
            baseline_instructions="R0 baseline instructions.",
            candidate_instructions="R1 candidate instructions.",
            task_revision="mock-task-v1",
            scorer_revision="inspect-match-v1",
            output_dir=output_dir,
            run_kwargs={"display": "none"},
        )
        report = result["report"]
        if report.n_pairs != 1 or report.mean_delta != 0.0:
            raise RuntimeError(f"unexpected paired mock report: {report!r}")
        if not (output_dir / "campaign.json").is_file():
            raise RuntimeError("campaign provenance record was not written")
        print("Inspect fresh-session R0/R1 paired campaign PASS (mock only)")


if __name__ == "__main__":
    main()
