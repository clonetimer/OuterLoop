import json

import pytest

from outerloop import ContentRegistry, EvidenceSnapshot, propose_content


def test_candidate_proposal_requires_gold_exclusion_and_stays_unapproved(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "run-summary.txt").write_text("The agent missed a required validation step.", encoding="utf-8")
    evidence = EvidenceSnapshot(source, tmp_path / "evidence")
    evidence.add_file(source / "run-summary.txt", "run-summary.txt", required=True)
    evidence.freeze(source_run_id="run-42", task_revision="task-v3", gold_excluded=True)

    response = json.dumps({
        "rationale": "Add a preflight validation checklist based on the observed failure.",
        "assets": [{
            "asset_id": "root-instructions",
            "kind": "instructions",
            "path": "AGENTS.md",
            "content": "Before execution, check required inputs.",
            "applicability": "All execution tasks.",
        }, {
            "asset_id": "preflight-checklist",
            "kind": "skill",
            "path": "skills/preflight/SKILL.md",
            "content": "---\nname: preflight\ndescription: validate before execution\n---\nCheck inputs before execution.",
            "applicability": "Use when an agent prepares to execute a multi-step task.",
        }],
    })

    def generator(prompt: str) -> str:
        assert "BEGIN UNTRUSTED EVIDENCE JSON" in prompt
        assert "The agent missed a required validation step." in prompt
        return response

    proposal = propose_content(
        proposal_id="proposal-001",
        version="0.1.0",
        evidence_dir=tmp_path / "evidence",
        destination=tmp_path / "candidate",
        generator=generator,
    )
    assert {asset.asset_id for asset in proposal.assets} == {
        "root-instructions",
        "preflight-checklist",
    }
    receipt = json.loads((tmp_path / "candidate/proposal.json").read_text())
    assert receipt["status"] == "candidate_not_approved"

    registry = ContentRegistry(tmp_path / "registry")
    registry.register(tmp_path / "candidate", version="0.1.0", assets=proposal.assets)
    assert registry.active_version is None
    with pytest.raises(PermissionError):
        registry.activate("0.1.0", approval="review-1", gate_passed=False)


def test_candidate_proposal_refuses_evidence_without_gold_exclusion(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("trace", encoding="utf-8")
    evidence = EvidenceSnapshot(source, tmp_path / "evidence")
    evidence.add_file(source / "trace.txt", "trace.txt", required=True)
    evidence.freeze(source_run_id="run-1", task_revision="task-1", gold_excluded=False)
    with pytest.raises(PermissionError):
        propose_content(
            proposal_id="proposal-002",
            version="0.1.0",
            evidence_dir=tmp_path / "evidence",
            destination=tmp_path / "candidate",
            generator=lambda prompt: "{}",
        )


def test_candidate_proposal_rejects_path_traversal(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("trace", encoding="utf-8")
    evidence = EvidenceSnapshot(source, tmp_path / "evidence")
    evidence.add_file(source / "trace.txt", "trace.txt", required=True)
    evidence.freeze(source_run_id="run-1", task_revision="task-1", gold_excluded=True)
    response = json.dumps({
        "rationale": "unsafe path test",
        "assets": [{
            "asset_id": "unsafe-asset",
            "kind": "knowledge",
            "path": "../outside.md",
            "content": "unsafe",
            "applicability": "test",
        }],
    })
    with pytest.raises(ValueError):
        propose_content(
            proposal_id="proposal-003",
            version="0.1.0",
            evidence_dir=tmp_path / "evidence",
            destination=tmp_path / "candidate",
            generator=lambda prompt: response,
        )


def test_candidate_proposal_requires_root_instruction_asset(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("trace", encoding="utf-8")
    evidence = EvidenceSnapshot(source, tmp_path / "evidence")
    evidence.add_file(source / "trace.txt", "trace.txt", required=True)
    evidence.freeze(source_run_id="run-1", task_revision="task-1", gold_excluded=True)
    response = json.dumps({
        "rationale": "Only a skill is not a complete experience package.",
        "assets": [{
            "asset_id": "skill-only",
            "kind": "skill",
            "path": "skills/preflight/SKILL.md",
            "content": "Check all required inputs.",
            "applicability": "Preflight tasks.",
        }],
    })
    with pytest.raises(ValueError, match="exactly one root"):
        propose_content(
            proposal_id="proposal-no-root",
            version="0.1.0",
            evidence_dir=tmp_path / "evidence",
            destination=tmp_path / "candidate",
            generator=lambda prompt: response,
        )
