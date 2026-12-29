import json

from outerloop import AssetKind, ContentAsset, ContentRegistry, EvidenceSnapshot
from outerloop.experience import ExperienceSpec
from outerloop.identity import tree_digest
from outerloop.inspect_evolution import run_evolution


def test_relayed_inspect_evolution_materializes_valid_unapproved_experience(monkeypatch, tmp_path):
    import outerloop.inspect_evolution as evolution

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("The agent skipped a safety preflight.", encoding="utf-8")
    evidence_dir = tmp_path / "evidence"
    snapshot = EvidenceSnapshot(source, evidence_dir)
    snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
    snapshot.freeze(
        source_run_id="run-001",
        task_revision="task-v1",
        gold_excluded=True,
    )

    response = json.dumps({
        "rationale": "Capture the missed preflight as reusable external content.",
        "assets": [
            {
                "asset_id": "root-instructions",
                "kind": "instructions",
                "path": "AGENTS.md",
                "content": "Before execution, verify safety preconditions.",
                "applicability": "Before multi-step execution.",
            },
            {
                "asset_id": "preflight-skill",
                "kind": "skill",
                "path": "skills/preflight/SKILL.md",
                "content": "Check every precondition and report missing evidence.",
                "applicability": "For tasks with safety preconditions.",
            },
            {
                "asset_id": "safety-policy",
                "kind": "policy",
                "path": "policies/safety.md",
                "content": "Do not proceed when required evidence is absent.",
                "applicability": "Safety-sensitive tasks.",
            },
        ],
    })
    monkeypatch.setattr(
        evolution,
        "_relay_generator",
        lambda model_name, base_url: lambda prompt: response,
    )
    monkeypatch.setenv("REMOTE_PROXY", "http://127.0.0.1:8765")
    registry = ContentRegistry(tmp_path / "registry")
    parent_source = tmp_path / "parent-source"
    parent_source.mkdir()
    parent_text = "Parent instructions."
    (parent_source / "AGENTS.md").write_text(parent_text, encoding="utf-8")
    import hashlib

    parent_asset = ContentAsset(
        asset_id="parent-instructions",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version="0.0.9",
        source="offline-parent",
        applicability="general",
        sha256=hashlib.sha256(parent_text.encode()).hexdigest(),
    )
    registry.register(parent_source, version="0.0.9", assets=(parent_asset,))
    output = tmp_path / "experience"
    receipt = run_evolution(
        model_name="anthropic/mock-model",
        proposal_id="proposal-001",
        version="0.1.0",
        evidence_dir=evidence_dir,
        output_dir=output,
        parent_version="0.0.9",
    )
    assert receipt["status"] == "candidate_not_approved"
    assert receipt["experience_tree_sha256"] == tree_digest(output)
    assert (output / "AGENTS.md").is_file()
    assert (output / "skills/preflight/SKILL.md").is_file()
    assert (output / "policies/safety.md").is_file()
    assert (output / "metadata/proposal.json").is_file()
    assert ExperienceSpec(output, receipt["experience_tree_sha256"]).verify()["files"] == 4
    registered = registry.register_proposal(output)
    assert registered.is_dir()
    manifest = json.loads((registered / "content-manifest.json").read_text(encoding="utf-8"))
    assert manifest["parent_version"] == "0.0.9"
    assert registry.active_version is None
    assert registry.active_content() == {}


def test_relayed_inspect_evolution_rejects_non_loopback_proxy(monkeypatch, tmp_path):
    import outerloop.inspect_evolution as evolution

    monkeypatch.setenv("REMOTE_PROXY", "https://provider.example/v1")
    try:
        evolution._relay_generator("openai/model", "https://provider.example/v1")
    except ValueError as exc:
        assert "isolated loopback model relay" in str(exc)
    else:
        raise AssertionError("non-loopback model endpoint was accepted")
