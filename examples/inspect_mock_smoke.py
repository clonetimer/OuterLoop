"""Offline end-to-end smoke test for the real Inspect execution and log APIs."""

from pathlib import Path
from tempfile import TemporaryDirectory

from inspect_ai import Task, eval
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput, get_model
from inspect_ai.scorer import match
from inspect_ai.solver import generate

from outerloop.inspect_ai import read_inspect_samples, with_external_instructions


def main() -> None:
    task = Task(
        dataset=[Sample(input="Return exactly GREEN.", target="GREEN", id="smoke-001")],
        solver=with_external_instructions(generate(), "Answer exactly as requested."),
        scorer=match(),
    )
    model = get_model(
        "mockllm/model",
        custom_outputs=[ModelOutput.from_content(model="mockllm/model", content="GREEN")],
    )
    with TemporaryDirectory(prefix="outerloop-inspect-") as directory:
        log_dir = Path(directory)
        logs = eval(task, model=model, log_dir=str(log_dir), display="none")
        if not logs or logs[0].status != "success":
            raise RuntimeError("Inspect mock evaluation did not complete successfully")
        candidates = list(log_dir.glob("*.eval")) + list(log_dir.glob("*.json"))
        if len(candidates) != 1:
            raise RuntimeError(f"expected one Inspect log, found {len(candidates)}")
        rows = read_inspect_samples(candidates[0])
        if len(rows) != 1 or rows[0]["item_id"] != "smoke-001" or rows[0]["score"] != 1.0 or rows[0]["raw_score"] != "C":
            raise RuntimeError(f"unexpected Inspect sample export: {rows!r}")
        print("Inspect mock evaluation and OuterLoop log ingestion PASS")


if __name__ == "__main__":
    main()
