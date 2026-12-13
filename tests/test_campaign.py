import json

import pytest

from outerloop import EvidenceSnapshot, run_campaign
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
        receipt = {
            "completed": completed,
            "experience_tree_sha256": tree_digest(experience_dir),
            "stopped_processes": [],
        }
        (experience_dir.parent / "collection.json").write_text(
            json.dumps(receipt), encoding="utf-8"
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
    assert json.loads((tmp_path / "campaign/campaign-state.json").read_text())["status"] == "completed"


def test_incomplete_collection_never_starts_r1_or_freezes(tmp_path):
    source_run = tmp_path / "source-run"
    source_run.mkdir()
    (source_run / "trace.txt").write_text("trace", encoding="utf-8")
    r1_calls = []

    def r0_runner(session_id, output_dir):
        return {"items": [{"item_id": "a", "score": 0.0}]}

    def r1_runner(session_id, frozen_dir, output_dir):
        r1_calls.append(session_id)
        return {"items": [{"item_id": "a", "score": 1.0}]}

    with pytest.raises(ValueError, match="did not complete"):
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
