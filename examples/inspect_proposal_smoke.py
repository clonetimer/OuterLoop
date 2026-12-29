"""Use Inspect's model API to generate a schema-validated external content candidate."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from inspect_ai.model import ModelOutput

from outerloop import EvidenceSnapshot, make_inspect_generator, propose_content


def main() -> None:
    proposal_json = json.dumps({
        "rationale": "Turn the observed missed check into an explicit preflight instruction.",
        "assets": [{
            "asset_id": "preflight-instruction",
            "kind": "instructions",
            "path": "AGENTS.md",
            "content": "Before execution, verify all required inputs and record missing evidence.",
            "applicability": "Use before an agent starts a multi-step execution task.",
        }],
    })
    generator = make_inspect_generator(
        "mockllm/model",
        model_args={
            "custom_outputs": [
                ModelOutput.from_content(model="mockllm/model", content=proposal_json)
            ]
        },
    )

    with TemporaryDirectory(prefix="outerloop-proposal-") as temporary:
        root = Path(temporary)
        source = root / "source"
        source.mkdir()
        (source / "trace.txt").write_text(
            "The run started without checking that all inputs were available.",
            encoding="utf-8",
        )
        evidence = EvidenceSnapshot(source, root / "evidence")
        evidence.add_file(source / "trace.txt", "trace.txt", required=True)
        evidence.freeze(
            source_run_id="mock-run-001",
            task_revision="mock-task-v1",
            gold_excluded=True,
        )
        candidate = propose_content(
            proposal_id="mock-proposal-001",
            version="0.1.0",
            evidence_dir=root / "evidence",
            destination=root / "candidate",
            generator=generator,
        )
        if candidate.assets[0].path != "AGENTS.md":
            raise RuntimeError(f"unexpected candidate assets: {candidate.assets!r}")
        receipt = json.loads((root / "candidate/proposal.json").read_text())
        if receipt["status"] != "candidate_not_approved":
            raise RuntimeError("proposal was activated without approval")
        print("Inspect-backed content proposal generation PASS (mock model only)")


if __name__ == "__main__":
    main()
