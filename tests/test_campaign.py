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


def _single_run(source_run, researcher, r1_calls):
    def r1(session, *_):
        r1_calls.append(session)
        return {"items": [{"item_id": "one", "score": 1.0}]}

    return {
        "source_run": source_run,
        "r0_runner": lambda *_: {"items": [{"item_id": "one", "score": 0.0}]},
        "evidence_builder": _build_evidence,
        "researcher": researcher,
        "r1_runner": r1,
    }


@pytest.mark.parametrize(
    "exit_code,timeout,cleanup",
    [(0, False, False), (0, False, None), (124, True, True), (137, False, True)],
)
def test_failure_diagnostics_no_receipt_and_explicit_new_campaign(
    tmp_path, exit_code, timeout, cleanup
):
    from dataclasses import replace

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("evidence")
    root = tmp_path / "failed"
    r1_calls = []

    def failed(*args):
        return replace(
            _researcher()(*args),
            exit_code=exit_code,
            timed_out=timeout,
            container_name="outerloop-test",
            cleanup_verified=cleanup,
            stderr="raw-untrusted-message",
            stdout="private contents",
        )

    with pytest.raises(ValueError, match="did not complete successfully"):
        run_campaign(root, **_single_run(source, failed, r1_calls))
    assert not r1_calls
    assert not (root / "collected/collection.json").exists()
    assert not (root / "frozen_experience").exists()
    record = (root / "campaign-state.json").read_text()
    assert "raw-untrusted-message" not in record
    assert "private contents" not in record
    state = json.loads(record)
    assert state["status"] == "failed"
    assert state["sandbox"]["cleanup_verified"] is cleanup
    assert state["sandbox"]["exit_code"] == exit_code
    assert state["sandbox"]["timed_out"] is timeout
    assert state["sandbox"]["container_name"] == "outerloop-test"
    assert state["collection"] is None
    with pytest.raises(ValueError, match="automatic retry"):
        run_campaign(root, **_single_run(source, _researcher(), r1_calls))
    fresh = run_campaign(tmp_path / "fresh", **_single_run(source, _researcher(), r1_calls))
    assert fresh.status == "completed"
    assert len(r1_calls) == 1
    assert state["r0"]["session_id"] != fresh.r0.session_id
    assert (root / "campaign-state.json").read_text() == record


def test_operator_interrupt_is_terminal(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("evidence")
    calls = []

    def interrupted(*_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_campaign(tmp_path / "campaign", **_single_run(source, interrupted, calls))
    state = json.loads((tmp_path / "campaign/campaign-state.json").read_text())
    assert state["status"] == "interrupted" and state["phase"] == "evidence_frozen"
    assert state["collection"] is None and not calls


def test_receipt_validation_rechecks_cleanup_and_image_digest(tmp_path):
    from dataclasses import replace

    from outerloop.campaign import require_collection

    package = tmp_path / "experience"
    result = _researcher()(tmp_path, package)
    with pytest.raises(ValueError, match="immutable sandbox image digest"):
        write_collection_receipt(tmp_path, package, replace(result, image="sha256:bad"))
    verified = replace(result, container_name="outerloop-test", cleanup_verified=True)
    receipt = write_collection_receipt(tmp_path, package, verified)
    path = tmp_path / "collection.json"
    assert require_collection(path, package)["cleanup_verified"] is True
    for change in (
        {"cleanup_verified": False},
        {"cleanup_verified": None},
        {"container_name": ""},
        {"container_name": None},
        {"image": "sha256:bad"},
        {"exit_code": False},
    ):
        path.write_text(json.dumps({**receipt, **change}))
        with pytest.raises(ValueError):
            require_collection(path, package)


def test_changed_evidence_fails_before_host_receipt(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("evidence")
    calls = []

    def changed(evidence, experience):
        result = _researcher()(evidence, experience)
        trace = evidence / "trace.txt"
        trace.chmod(0o644)
        trace.write_text("changed after launch")
        return result

    with pytest.raises(ValueError, match="evidence snapshot"):
        run_campaign(tmp_path / "campaign", **_single_run(source, changed, calls))
    assert not calls
    assert not (tmp_path / "campaign/collected/collection.json").exists()


def test_context_limit_checked_before_r1_and_actual_digest_must_match(tmp_path):
    from outerloop.identity import sha256_bytes
    from outerloop.inspect_runtime import _experience_instructions

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("trace")
    calls = []

    def run(name, budget, incorrect=False):
        def r1(session, frozen, output):
            calls.append(session)
            context = _experience_instructions(frozen).encode()
            return {"items": [{"item_id": "i", "score": 1.0}],
                    "instructions_sha256": "0" * 64 if incorrect else sha256_bytes(context)}

        return run_campaign(
            tmp_path / name, source_run=source, max_context_bytes=budget,
            r0_runner=lambda *_: {"items": [{"item_id": "i", "score": 0.0}]},
            evidence_builder=_build_evidence, researcher=_researcher(), r1_runner=r1,
        )

    with pytest.raises(ValueError, match="positive"):
        run("bad", True)
    assert not (tmp_path / "bad").exists()
    with pytest.raises(ValueError, match="byte budget"):
        run("over", 1)
    assert not calls and not (tmp_path / "over/R1").exists()
    state = json.loads((tmp_path / "over/campaign-state.json").read_bytes())
    assert state["status"] == "failed" and state["phase"] == "experience_frozen"
    limit = state["frozen"]["context_bytes"]
    assert run("equal", limit).status == "completed"
    with pytest.raises(ValueError, match="instruction digest"):
        run("different", limit, incorrect=True)
