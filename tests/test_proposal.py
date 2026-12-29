import hashlib
import json
from pathlib import Path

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


def test_reviewed_content_appears_once_and_cannot_shadow_frozen_input():
    from outerloop.proposal import build_proposal_prompt

    evidence = {"current_content/AGENTS.md": "UNIQUE-CONTENT", "trace.txt": "trace"}
    prompt = build_proposal_prompt(
        evidence_manifest={}, evidence=evidence, current_content={"AGENTS.md": "UNIQUE-CONTENT"}
    )
    assert prompt.count("UNIQUE-CONTENT") == 1
    assert "current_content/AGENTS.md" in prompt
    assert len(evidence) == 2
    with pytest.raises(ValueError, match="differs"):
        build_proposal_prompt(evidence_manifest={}, evidence=evidence, current_content={"AGENTS.md": "new"})


def test_prompt_cannot_mix_a_reviewed_group_with_other_content():
    from outerloop.proposal import build_proposal_prompt

    frozen = {"AGENTS.md": "approved", "experience/a.md": "note"}
    evidence = {f"current_content/{name}": text for name, text in frozen.items()}
    for replacement in ({"AGENTS.md": "approved"}, {**frozen, "experience/b.md": "extra"}):
        with pytest.raises(ValueError, match="differs"):
            build_proposal_prompt(
                evidence_manifest={}, evidence=evidence, current_content=replacement
            )
    assert build_proposal_prompt(evidence_manifest={}, evidence=evidence) == build_proposal_prompt(
        evidence_manifest={}, evidence=evidence, current_content=frozen
    )
    assert "approved" in build_proposal_prompt(
        evidence_manifest={}, evidence={"trace": "ok"}, current_content=frozen
    )


def _candidate(tmp_path, *notes):
    snapshot = EvidenceSnapshot(tmp_path, tmp_path / "evidence")
    snapshot.add_text("trace.txt", "trace")
    snapshot.freeze(source_run_id="r0", task_revision="t", gold_excluded=True)
    assets = [
        {
            "asset_id": f"item-{i}",
            "kind": kind,
            "path": path,
            "content": "确认\n内容\r\n",
            "applicability": "general",
        }
        for i, (kind, path) in enumerate([("instructions", "AGENTS.md"), *notes])
    ]
    return propose_content(
        proposal_id="proposed",
        version="v1",
        evidence_dir=snapshot.destination,
        destination=tmp_path / "candidate",
        generator=lambda _: json.dumps({"assets": assets}),
    )


@pytest.mark.parametrize(
    "kind, path",
    [
        ("experience", "experience/b.MD"),
        ("knowledge", "knowledge/b.Md"),
        ("policy", "policies/b.mD"),
        ("experience", "experience/A.md"),
        ("experience", "experience//b.md"),
        ("experience", r"experience/b\c.md"),
        ("experience", "experience/b:c.md"),
        ("experience", "experience/NUL.md"),
        ("experience", "experience/b./c.md"),
        ("skill", "skills/check?/SKILL.md"),
    ],
)
def test_proposal_rejects_ambiguous_or_unrenderable_paths_before_writing(tmp_path, kind, path):
    with pytest.raises(ValueError):
        _candidate(tmp_path, ("experience", "experience/a.md"), (kind, path))
    assert not (tmp_path / "candidate").exists()


def test_candidate_writes_the_exact_hashed_bytes_on_windows(tmp_path, monkeypatch):
    original = Path.open

    def windows_open(path, mode="r", *args, **kwargs):
        if mode == "w" and path.suffix == ".md" and kwargs.get("newline") is None:
            kwargs["newline"] = "\r\n"
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", windows_open)
    candidate = _candidate(tmp_path, ("experience", "experience/记录.md"))
    for asset in candidate.assets:
        data = (Path(candidate.path) / asset.path).read_bytes()
        assert data == "确认\n内容\r\n".encode()
        assert hashlib.sha256(data).hexdigest() == asset.sha256
