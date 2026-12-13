import json

from outerloop import (
    EvidenceSnapshot,
    RelayConfig,
    SandboxResult,
    make_docker_researcher,
)
from outerloop.identity import tree_digest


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
        assert kwargs["environment"] is None
        output = kwargs["output_dir"]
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
