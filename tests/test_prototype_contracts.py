import pytest

from outerloop import (
    ExperienceSpec,
    allowed_paths,
    check_base_url,
    check_isolation,
    forward_headers,
    freeze_experience,
    gateway_target,
    validate_request,
)
from outerloop.identity import tree_digest


def test_experience_spec_and_freeze(tmp_path):
    source = tmp_path / "candidate"
    skill = source / "skills" / "telemetry-review"
    skill.mkdir(parents=True)
    (source / "CLAUDE.md").write_text("Use only evidence.", encoding="utf-8")
    (skill / "SKILL.md").write_text("---\nname: telemetry-review\ndescription: review telemetry\n---\n", encoding="utf-8")
    (skill / "check.py").write_text("print('review')\n", encoding="utf-8")
    digest = tree_digest(source)
    summary = ExperienceSpec(source, digest).verify()
    assert summary["files"] == 3
    frozen = freeze_experience(source, tmp_path / "frozen")
    assert frozen["tree_sha256"] == digest
    assert ExperienceSpec(tmp_path / "frozen", digest).verify()["files"] == 3
    assert (tmp_path / "frozen/skills/telemetry-review").stat().st_mode & 0o222 == 0


def test_experience_requires_exactly_one_root_instruction(tmp_path):
    source = tmp_path / "candidate"
    source.mkdir()
    (source / "CLAUDE.md").write_text("A", encoding="utf-8")
    (source / "AGENTS.md").write_text("B", encoding="utf-8")
    with pytest.raises(ValueError):
        ExperienceSpec(source, tree_digest(source)).verify()


def test_experience_rejects_symlinks(tmp_path):
    source = tmp_path / "candidate"
    source.mkdir()
    (source / "CLAUDE.md").write_text("A", encoding="utf-8")
    external = tmp_path / "external.txt"
    external.write_text("external", encoding="utf-8")
    (source / "linked.txt").symlink_to(external)
    with pytest.raises(ValueError):
        ExperienceSpec(source, tree_digest(source)).verify()


def test_model_relay_restricts_paths_tools_and_model():
    check_base_url("https://model.example/v1")
    with pytest.raises(ValueError):
        check_base_url("file:///tmp/model.sock")
    assert allowed_paths(False) == {"/v1/messages", "/v1/messages/count_tokens"}
    assert allowed_paths(True) == {"/v1/responses"}
    assert validate_request(
        path="/v1/messages",
        body={"model": "frozen-model", "tools": []},
        model_name="frozen-model",
        codex=False,
    ) == (200, "ok")
    assert validate_request(
        path="/v1/messages",
        body={"model": "other-model", "tools": []},
        model_name="frozen-model",
        codex=False,
    )[0] == 403
    assert validate_request(
        path="/v1/messages",
        body={"model": "frozen-model", "tools": [{"type": "web_search"}]},
        model_name="frozen-model",
        codex=False,
    )[0] == 403
    assert forward_headers({"Authorization": "secret", "Host": "relay", "Content-Type": "application/json"}) == {
        "Authorization": "secret",
        "Content-Type": "application/json",
    }
    assert gateway_target("https://model.example/v1", codex=True) == "http://127.0.0.1:8765/v1"


def test_isolation_contract_checks_read_only_evidence_and_local_relay(tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    job = {
        "n_attempts": 1,
        "n_concurrent_trials": 1,
        "verifier": {"disable": True},
        "environment": {
            "mounts": [
                {"type": "bind", "source": str(evidence), "target": "/evidence", "read_only": True},
                {"type": "bind", "source": "/tmp/gateway", "target": "/run/model-api", "read_only": True},
            ]
        },
        "agents": [{
            "base_url": "http://127.0.0.1:8765",
            "kwargs": {"disable_web_search": True},
        }],
    }
    task_toml = (
        'network_mode = "no-network"\n'
        'gpus = 0\ncpus = 4\nmemory_mb = 16384\n'
        'disable = true\n'
    )
    assert check_isolation(job, task_toml) == []
    job["environment"]["mounts"][0]["read_only"] = False
    assert any("read-only" in item for item in check_isolation(job, task_toml))


def test_inspect_r1_context_includes_instruction_skill_knowledge_and_policy_assets(tmp_path):
    from outerloop.inspect_runtime import _experience_instructions
    from outerloop.identity import tree_digest

    root = tmp_path / "experience"
    (root / "skills" / "preflight").mkdir(parents=True)
    (root / "knowledge").mkdir()
    (root / "policies").mkdir()
    (root / "instructions").mkdir()
    (root / "CLAUDE.md").write_text("Root instructions.", encoding="utf-8")
    (root / "skills" / "preflight" / "SKILL.md").write_text("Preflight skill.", encoding="utf-8")
    (root / "knowledge" / "telemetry.md").write_text("Telemetry knowledge.", encoding="utf-8")
    (root / "policies" / "safety.md").write_text("Safety policy.", encoding="utf-8")
    (root / "instructions" / "format.md").write_text("Output format.", encoding="utf-8")
    context = _experience_instructions(root)
    for expected in (
        "Root instructions.",
        "Preflight skill.",
        "Telemetry knowledge.",
        "Safety policy.",
        "Output format.",
    ):
        assert expected in context
