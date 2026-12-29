from outerloop import (
    EvidenceSnapshot,
    RelayConfig,
    SandboxResult,
    make_docker_researcher,
)


def test_docker_researcher_wires_relay_and_collects_only_experience(monkeypatch, tmp_path):
    import outerloop.evolution_runtime as runtime

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("approved", encoding="utf-8")
    evidence_dir = tmp_path / "evidence"
    snapshot = EvidenceSnapshot(source, evidence_dir)
    snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
    evidence_receipt = snapshot.freeze(
        source_run_id="run-1",
        task_revision="task-1",
        gold_excluded=True,
    )
    collected = tmp_path / "collected"
    collected.mkdir()
    experience_dir = collected / "experience"

    def fake_run_sandbox(**kwargs):
        assert kwargs["image"] == "sha256:" + "a" * 64
        assert kwargs["model_socket_dir"].joinpath("endpoint.sock").is_socket()
        assert kwargs["environment"] == {"REMOTE_PROXY": "http://127.0.0.1:8765"}
        output = kwargs["output_dir"]
        output.mkdir()
        (output / "experience").mkdir()
        (output / "experience" / "CLAUDE.md").write_text(
            "Evidence-based experience.", encoding="utf-8"
        )
        return SandboxResult(
            image=kwargs["image"],
            exit_code=0,
            timed_out=False,
            stdout="",
            stderr="",
            evidence_tree_sha256=evidence_receipt["tree_sha256"],
            duration_seconds=0.1,
        )

    monkeypatch.setattr(runtime, "run_docker_sandbox", fake_run_sandbox)
    researcher = make_docker_researcher(
        image="sha256:" + "a" * 64,
        command=["python", "-m", "agent"],
        relay_config=RelayConfig(
            upstream_base_url="http://127.0.0.1:8000",
            model_name="frozen-model",
            upstream_headers={"Authorization": "Bearer host-secret"},
        ),
    )
    result = researcher(evidence_dir, experience_dir)
    assert result.exit_code == 0
    assert (experience_dir / "CLAUDE.md").is_file()
    assert not (collected / "sandbox-output").exists()
    assert not (collected / "model-relay").exists()


def test_docker_researcher_selects_codex_api_gateway_path(monkeypatch, tmp_path):
    import outerloop.evolution_runtime as runtime

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("approved", encoding="utf-8")
    evidence_dir = tmp_path / "evidence"
    snapshot = EvidenceSnapshot(source, evidence_dir)
    snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
    receipt = snapshot.freeze(
        source_run_id="run-2",
        task_revision="task-2",
        gold_excluded=True,
    )
    collected = tmp_path / "collected"
    collected.mkdir()

    def fake_run_sandbox(**kwargs):
        assert kwargs["environment"] == {"REMOTE_PROXY": "http://127.0.0.1:8765/v1"}
        output = kwargs["output_dir"]
        output.mkdir()
        (output / "experience").mkdir()
        (output / "experience" / "CLAUDE.md").write_text("Evidence.", encoding="utf-8")
        return SandboxResult(
            image=kwargs["image"],
            exit_code=0,
            timed_out=False,
            stdout="",
            stderr="",
            evidence_tree_sha256=receipt["tree_sha256"],
            duration_seconds=0.1,
        )

    monkeypatch.setattr(runtime, "run_docker_sandbox", fake_run_sandbox)
    researcher = make_docker_researcher(
        image="sha256:" + "b" * 64,
        command=["python", "-m", "agent"],
        relay_config=RelayConfig(
            upstream_base_url="https://api.example.com",
            model_name="frozen-model",
            codex=True,
        ),
    )
    result = researcher(evidence_dir, collected / "experience")
    assert result.exit_code == 0


def test_inspect_evolution_researcher_builds_relayed_container_command():
    from outerloop.inspect_evolution import make_inspect_evolution_command

    command = make_inspect_evolution_command(
        model_name="openai/gpt-test",
        proposal_id="proposal-42",
        version="0.2.0",
    )
    assert command[:4] == ["python", "-m", "outerloop.inspect_evolution", "--model"]
    assert "openai/gpt-test" in command
    assert "--evidence-dir" in command
    assert "/evidence" in command
    assert "--output-dir" in command
    assert "/output/experience" in command
    child_command = make_inspect_evolution_command(
        model_name="openai/gpt-test",
        proposal_id="proposal-43",
        version="0.3.0",
        parent_version="0.2.0",
    )
    assert child_command[-2:] == ["--parent-version", "0.2.0"]


def test_unconfirmed_cleanup_leaves_candidate_uncollected(monkeypatch, tmp_path):
    from unittest.mock import Mock

    import outerloop.evolution_runtime as runtime

    relay = Mock()
    monkeypatch.setattr(runtime, "UnixModelRelay", lambda *_: relay)

    def fake_sandbox(**kwargs):
        produced = kwargs["output_dir"] / "experience"
        produced.mkdir(parents=True)
        (produced / "AGENTS.md").write_text("unreviewed candidate")
        return SandboxResult(
            image=kwargs["image"],
            exit_code=0,
            timed_out=False,
            stdout="",
            stderr="",
            evidence_tree_sha256="b" * 64,
            duration_seconds=0.1,
            container_name="outerloop-test",
            cleanup_verified=False,
        )

    monkeypatch.setattr(runtime, "run_docker_sandbox", fake_sandbox)
    researcher = make_docker_researcher(
        image="sha256:" + "a" * 64,
        command=["python", "agent.py"],
        relay_config=RelayConfig(
            upstream_base_url="http://127.0.0.1:8000",
            model_name="offline",
            upstream_headers={},
        ),
    )
    result = researcher(tmp_path / "evidence", tmp_path / "experience")
    assert not result.succeeded
    assert not (tmp_path / "experience").exists()
    assert (tmp_path / "sandbox-output/experience/AGENTS.md").is_file()
    assert not (tmp_path / "model-relay").exists()
    relay.shutdown.assert_called_once()
    relay.close.assert_called_once()
