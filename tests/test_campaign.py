import json

import pytest

from outerloop import (
    EvidenceSnapshot,
    SandboxResult,
    run_campaign,
    write_collection_receipt,
)
from outerloop.identity import tree_digest


def _build_evidence(source_run, evidence_dir, r0):
    snapshot = EvidenceSnapshot(source_run, evidence_dir)
    snapshot.add_file(source_run / "trace.txt", "trace.txt", required=True)
    return snapshot.freeze(
        source_run_id=r0.session_id,
        task_revision="task-v1",
        gold_excluded=True,
    )


def _researcher(completed=True):
    def run(evidence_dir, experience_dir):
        experience_dir.mkdir()
        (experience_dir / "CLAUDE.md").write_text(
            "Use evidence-based validation steps.", encoding="utf-8"
        )
        return SandboxResult(
            image="sha256:" + "a" * 64,
            exit_code=0 if completed else 1,
            timed_out=False,
            stdout="",
            stderr="",
            evidence_tree_sha256=tree_digest(evidence_dir),
            duration_seconds=0.01,
        )
    return run


def test_campaign_runs_r0_evolution_freeze_and_fresh_r1(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    (source_run / "trace.txt").write_text("Observed a missing validation.", encoding="utf-8")
    sessions = {}

    def r0_runner(session_id, output_dir):
        sessions["r0"] = session_id
        return {"items": [{"item_id": "sample-1", "score": 0.0}], "log_path": "R0/run.eval"}

    def r1_runner(session_id, frozen_dir, output_dir):
        sessions["r1"] = session_id
        assert (frozen_dir / "CLAUDE.md").is_file()
        assert frozen_dir.stat().st_mode & 0o222 == 0
        return {"items": [{"item_id": "sample-1", "score": 1.0}], "log_path": "R1/run.eval"}

    state = run_campaign(
        tmp_path / "campaign",
        source_run=source_run,
        r0_runner=r0_runner,
        evidence_builder=_build_evidence,
        researcher=_researcher(),
        r1_runner=r1_runner,
    )
    assert state.status == "completed"
    assert state.phase == "paired_verified"
    assert sessions["r0"] != sessions["r1"]
    assert state.paired_report["n_pairs"] == 1
    assert state.paired_report["mean_delta"] == 1.0
    receipt = json.loads((tmp_path / "campaign/collected/collection.json").read_text())
    assert receipt["completed"] is True
    assert receipt["exit_code"] == 0
    assert json.loads((tmp_path / "campaign/campaign-state.json").read_text())["status"] == "completed"


def test_failed_or_timed_out_sandbox_never_starts_r1(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    (source_run / "trace.txt").write_text("trace", encoding="utf-8")
    r1_calls = []

    def r0_runner(session_id, output_dir):
        return {"items": [{"item_id": "a", "score": 0.0}]}

    def r1_runner(session_id, frozen_dir, output_dir):
        r1_calls.append(session_id)
        return {"items": [{"item_id": "a", "score": 1.0}]}

    with pytest.raises(ValueError, match="did not complete successfully"):
        run_campaign(
            tmp_path / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=_build_evidence,
            researcher=_researcher(completed=False),
            r1_runner=r1_runner,
        )
    assert r1_calls == []
    state = json.loads((tmp_path / "campaign/campaign-state.json").read_text())
    assert state["status"] == "failed"
    assert not (tmp_path / "campaign/frozen_experience").exists()


def test_collection_receipt_is_host_owned_and_requires_digest_pinned_image(tmp_path):
    collection = tmp_path / "collected"
    experience = collection / "experience"
    experience.mkdir(parents=True)
    (experience / "CLAUDE.md").write_text("Use evidence.", encoding="utf-8")
    result = SandboxResult(
        image="busybox:latest",
        exit_code=0,
        timed_out=False,
        stdout="",
        stderr="",
        evidence_tree_sha256="b" * 64,
        duration_seconds=0.1,
    )
    with pytest.raises(ValueError, match="immutable sandbox image digest"):
        write_collection_receipt(collection, experience, result)
    assert not (collection / "collection.json").exists()


def test_campaign_root_cannot_be_reused_for_automatic_retry(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    root = tmp_path / "campaign"
    root.mkdir()
    with pytest.raises(ValueError, match="automatic retry is forbidden"):
        run_campaign(
            root,
            source_run=source_run,
            r0_runner=lambda *_: {},
            evidence_builder=lambda *_: {},
            researcher=lambda *_: None,
            r1_runner=lambda *_: {},
        )


def test_campaign_rejects_r1_mutation_of_frozen_experience(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    (source_run / "trace.txt").write_text("trace", encoding="utf-8")

    def r0_runner(session_id, output_dir):
        return {"items": [{"item_id": "a", "score": 0.5}]}

    def r1_runner(session_id, frozen_dir, output_dir):
        (frozen_dir / "CLAUDE.md").chmod(0o644)
        (frozen_dir / "CLAUDE.md").write_text("mutated", encoding="utf-8")
        return {"items": [{"item_id": "a", "score": 0.5}]}

    with pytest.raises(ValueError, match="modified the frozen experience"):
        run_campaign(
            tmp_path / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=_build_evidence,
            researcher=_researcher(),
            r1_runner=r1_runner,
        )


def test_campaign_rejects_r0_r1_sampling_configuration_drift(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    (source_run / "trace.txt").write_text("trace", encoding="utf-8")

    def r0_runner(session_id, output_dir):
        return {
            "items": [{"item_id": "a", "score": 0.5}],
            "model_spec": "mock/model",
            "run_config_sha256": "a" * 64,
            "task_fingerprint": "b" * 64,
            "task_revision": "task-v1",
            "scorer_revision": "scorer-v1",
        }

    def r1_runner(session_id, frozen_dir, output_dir):
        return {
            "items": [{"item_id": "a", "score": 0.6}],
            "model_spec": "mock/model",
            "run_config_sha256": "c" * 64,
            "task_fingerprint": "b" * 64,
            "task_revision": "task-v1",
            "scorer_revision": "scorer-v1",
        }

    with pytest.raises(ValueError, match="provenance mismatch: run_config_sha256"):
        run_campaign(
            tmp_path / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=_build_evidence,
            researcher=_researcher(),
            r1_runner=r1_runner,
        )


def test_campaign_rejects_missing_provenance_from_one_paired_arm(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    (source_run / "trace.txt").write_text("trace", encoding="utf-8")

    def r0_runner(session_id, output_dir):
        return {
            "items": [{"item_id": "a", "score": 0.5}],
            "task_fingerprint": "b" * 64,
        }

    def r1_runner(session_id, frozen_dir, output_dir):
        return {"items": [{"item_id": "a", "score": 0.6}]}

    with pytest.raises(ValueError, match="provenance is missing from one arm: task_fingerprint"):
        run_campaign(
            tmp_path / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=_build_evidence,
            researcher=_researcher(),
            r1_runner=r1_runner,
        )
