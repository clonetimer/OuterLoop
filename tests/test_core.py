import hashlib
import json

import pytest

from outerloop import EvidenceSnapshot, GatePolicy, compare_rows, evaluate_gate


def test_evidence_is_explicit_redacted_and_frozen(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("token=secret", encoding="utf-8")
    snapshot = EvidenceSnapshot(source, tmp_path / "evidence", secrets=("secret",))
    assert snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
    receipt = snapshot.freeze(source_run_id="run-1", task_revision="abc123")
    manifest = json.loads((tmp_path / "evidence/evidence.json").read_text())
    assert manifest["files"]["trace.txt"] == hashlib.sha256(b"token=[REDACTED]").hexdigest()
    assert "secret" not in (tmp_path / "evidence/trace.txt").read_text()
    assert receipt["tree_sha256"]
    with pytest.raises(ValueError):
        snapshot.add_text("later.txt", "mutation")


def test_evidence_rejects_path_traversal(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    snapshot = EvidenceSnapshot(source, tmp_path / "evidence")
    with pytest.raises(ValueError):
        snapshot.add_text("../escape.txt", "bad")


def test_pairing_is_strict_and_reports_all_items():
    report = compare_rows(
        [{"item_id": "a", "score": 1}, {"item_id": "b", "score": 0}],
        [{"item_id": "a", "score": 0}, {"item_id": "b", "score": 1}],
    )
    assert report.n_pairs == 2
    assert report.mean_delta == 0
    assert report.improved == report.regressed == 1
    assert len(report.per_item) == 2


def test_pairing_rejects_mismatched_ids():
    with pytest.raises(ValueError):
        compare_rows([{"item_id": "a", "score": 1}], [{"item_id": "b", "score": 1}])


def test_gate_fails_closed():
    report = compare_rows([{"item_id": "a", "score": 1}], [{"item_id": "a", "score": 0}])
    result = evaluate_gate(report, GatePolicy(min_pairs=1), safety_passed=True, human_approved=False)
    assert not result.passed
    assert "human_approval_missing" in result.reasons

def test_windows_paths_are_rejected_on_posix():
    from outerloop.identity import safe_relative

    with pytest.raises(ValueError):
        safe_relative(r"C:\\private\\secret.txt")
    with pytest.raises(ValueError):
        safe_relative(r"folder\\..\\secret.txt")


def test_evidence_rejects_symlinked_parent(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "trace.txt").write_text("do not include", encoding="utf-8")
    (source / "linked").symlink_to(outside, target_is_directory=True)
    snapshot = EvidenceSnapshot(source, tmp_path / "evidence")
    assert not snapshot.add_file(source / "linked" / "trace.txt", "trace.txt")


def test_content_registry_requires_gate_and_approval_and_can_rollback(tmp_path):
    import hashlib

    from outerloop import AssetKind, ContentAsset, ContentRegistry

    source = tmp_path / "candidate"
    source.mkdir()
    payload = "Follow the reviewed procedure."
    (source / "AGENTS.md").write_text(payload, encoding="utf-8")
    asset = ContentAsset(
        asset_id="base-instructions",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version="1.0.0",
        source="reviewed-source",
        applicability="general-content",
        sha256=hashlib.sha256(payload.encode()).hexdigest(),
    )
    registry = ContentRegistry(tmp_path / "registry")
    registry.register(source, version="1.0.0", assets=(asset,))
    with pytest.raises(PermissionError):
        registry.activate("1.0.0", approval="review-1", gate_passed=False)
    with pytest.raises(PermissionError):
        registry.activate("1.0.0", approval="", gate_passed=True)
    registry.activate("1.0.0", approval="review-1", gate_passed=True)
    assert registry.active_version == "1.0.0"

    second_source = tmp_path / "candidate-v2"
    second_source.mkdir()
    second_payload = "Follow the revised reviewed procedure."
    (second_source / "AGENTS.md").write_text(second_payload, encoding="utf-8")
    second_asset = ContentAsset(
        asset_id="base-instructions",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version="2.0.0",
        source="reviewed-source-v2",
        applicability="general-content",
        sha256=hashlib.sha256(second_payload.encode()).hexdigest(),
    )
    registry.register(second_source, version="2.0.0", assets=(second_asset,))
    registry.activate("2.0.0", approval="review-2", gate_passed=True)
    assert registry.active_version == "2.0.0"

    registry.rollback("1.0.0", approval="rollback-review", gate_passed=True)
    assert registry.active_version == "1.0.0"
    history = (tmp_path / "registry/activation-history.jsonl").read_text().splitlines()
    assert len(history) == 3
    assert json.loads(history[-1])["action"] == "rollback"


def test_content_registry_rejects_duplicate_version(tmp_path):
    import hashlib

    from outerloop import AssetKind, ContentAsset, ContentRegistry

    source = tmp_path / "candidate"
    source.mkdir()
    payload = "candidate"
    (source / "skills" / "demo").mkdir(parents=True)
    (source / "skills" / "demo" / "SKILL.md").write_text(payload, encoding="utf-8")
    asset = ContentAsset(
        asset_id="skill",
        kind=AssetKind.SKILL,
        path="skills/demo/SKILL.md",
        version="1.0.0",
        source="test",
        applicability="test",
        sha256=hashlib.sha256(payload.encode()).hexdigest(),
    )
    registry = ContentRegistry(tmp_path / "registry")
    registry.register(source, version="1.0.0", assets=(asset,))
    with pytest.raises(ValueError):
        registry.register(source, version="1.0.0", assets=(asset,))


def test_paired_bootstrap_interval_is_reproducible_and_blocks_uncertain_gain():
    from outerloop import bootstrap_mean_delta_ci

    report = compare_rows(
        [{"item_id": str(i), "score": 1.0} for i in range(30)],
        [{"item_id": str(i), "score": 0.9} for i in range(30)],
    )
    first = bootstrap_mean_delta_ci(report, resamples=500)
    second = bootstrap_mean_delta_ci(report, resamples=500)
    assert first == second
    assert first[0] > 0
    result = evaluate_gate(
        report,
        GatePolicy(min_pairs=30, bootstrap_resamples=500),
        safety_passed=True,
        human_approved=True,
    )
    assert result.passed
    assert result.ci_lower is not None and result.ci_lower > 0


def test_frozen_evidence_loader_detects_tampering_and_unlisted_files(tmp_path):
    from outerloop import load_evidence_snapshot

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("original", encoding="utf-8")
    snapshot = EvidenceSnapshot(source, tmp_path / "evidence")
    snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
    snapshot.freeze(source_run_id="run-1", task_revision="task-1", gold_excluded=True)
    manifest, files, digest = load_evidence_snapshot(
        tmp_path / "evidence",
        require_gold_excluded=True,
    )
    assert manifest["gold_excluded"] is True
    assert files["trace.txt"] == "original"
    assert len(digest) == 64

    trace = tmp_path / "evidence/trace.txt"
    trace.chmod(0o644)
    trace.write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_evidence_snapshot(tmp_path / "evidence", require_gold_excluded=True)


def test_frozen_evidence_loader_rejects_unlisted_file(tmp_path):
    from outerloop import load_evidence_snapshot

    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.txt").write_text("trace", encoding="utf-8")
    snapshot = EvidenceSnapshot(source, tmp_path / "evidence")
    snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
    snapshot.freeze(source_run_id="run-1", task_revision="task-1", gold_excluded=True)
    evidence = tmp_path / "evidence"
    evidence.chmod(0o755)
    (evidence / "extra.txt").write_text("not in manifest", encoding="utf-8")
    with pytest.raises(ValueError, match="unlisted"):
        load_evidence_snapshot(evidence, require_gold_excluded=True)


def test_paired_report_includes_dispersion_and_reproducible_permutation_test():
    from outerloop import paired_permutation_p_value

    report = compare_rows(
        [{"item_id": str(i), "score": 1.0} for i in range(30)],
        [{"item_id": str(i), "score": 0.9} for i in range(30)],
    )
    assert report.median_delta == pytest.approx(0.1)
    assert report.stddev_delta == pytest.approx(0.0)
    first = paired_permutation_p_value(report, resamples=1000, seed=17)
    second = paired_permutation_p_value(report, resamples=1000, seed=17)
    assert first == second
    assert 0 < first <= 0.01


def test_registry_returns_only_hash_verified_active_assets(tmp_path):
    import hashlib

    from outerloop import AssetKind, ContentAsset, ContentRegistry

    source = tmp_path / "candidate"
    source.mkdir()
    text = "Current approved instructions."
    (source / "AGENTS.md").write_text(text, encoding="utf-8")
    asset = ContentAsset(
        asset_id="active-instructions",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version="1.0",
        source="reviewed",
        applicability="general",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
    )
    registry = ContentRegistry(tmp_path / "registry")
    registry.register(source, version="1.0", assets=(asset,))
    assert registry.active_content() == {}
    registry.activate("1.0", approval="human-review-001", gate_passed=True)
    assert registry.active_content() == {"AGENTS.md": text}


def test_critical_task_regression_is_derived_from_sample_metadata():
    r1 = [
        {"item_id": "critical-1", "score": 0.0, "metadata": {"critical": True}},
        {"item_id": "normal-1", "score": 1.0},
        {"item_id": "normal-2", "score": 1.0},
    ]
    r0 = [
        {"item_id": "critical-1", "score": 1.0, "metadata": {"critical": True}},
        {"item_id": "normal-1", "score": 0.0},
        {"item_id": "normal-2", "score": 0.0},
    ]
    report = compare_rows(r1, r0)
    assert report.mean_delta > 0
    assert report.critical_regressions == 1
    gate = evaluate_gate(
        report,
        GatePolicy(min_pairs=1, min_ci_lower=None, max_p_value=None),
        safety_passed=True,
        human_approved=True,
    )
    assert not gate.passed
    assert "critical_regressions:1" in gate.reasons


def test_critical_marker_must_be_boolean():
    with pytest.raises(TypeError, match="critical marker"):
        compare_rows(
            [{"item_id": "a", "score": 1.0, "critical": "yes"}],
            [{"item_id": "a", "score": 0.0}],
        )


def test_absolute_r1_quality_threshold_blocks_low_quality_gain():
    report = compare_rows(
        [{"item_id": str(i), "score": 0.5} for i in range(30)],
        [{"item_id": str(i), "score": 0.4} for i in range(30)],
    )
    gate = evaluate_gate(
        report,
        GatePolicy(
            min_pairs=30,
            min_r1_mean=0.7,
            min_ci_lower=None,
            max_p_value=None,
        ),
        safety_passed=True,
        human_approved=True,
    )
    assert not gate.passed
    assert any(reason.startswith("r1_absolute_score_below_threshold") for reason in gate.reasons)


def test_slice_stratified_reports_preserve_each_evaluation_stratum():
    from outerloop import compare_slices

    r1 = [
        {"item_id": "a1", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "a2", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "b1", "score": 0.0, "metadata": {"slice": "hard"}},
        {"item_id": "b2", "score": 0.0, "metadata": {"slice": "hard"}},
    ]
    r0 = [
        {"item_id": "a1", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "a2", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "b1", "score": 1.0, "metadata": {"slice": "hard"}},
        {"item_id": "b2", "score": 1.0, "metadata": {"slice": "hard"}},
    ]
    slices = compare_slices(r1, r0)
    assert set(slices) == {"easy", "hard"}
    assert slices["easy"].mean_delta == 1.0
    assert slices["hard"].mean_delta == -1.0


def test_slice_gate_rejects_hidden_stratum_regression_despite_positive_overall_mean():
    from outerloop import compare_slices

    r1 = [
        {"item_id": "easy-1", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "easy-2", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "hard-1", "score": 0.0, "metadata": {"slice": "hard"}},
    ]
    r0 = [
        {"item_id": "easy-1", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "easy-2", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "hard-1", "score": 0.5, "metadata": {"slice": "hard"}},
    ]
    overall = compare_rows(r1, r0)
    slices = compare_slices(r1, r0)
    assert overall.mean_delta > 0
    result = evaluate_gate(
        overall,
        GatePolicy(
            min_pairs=1,
            min_ci_lower=None,
            max_p_value=None,
            min_slice_mean_delta=0.0,
            max_slice_regression_fraction=0.5,
        ),
        safety_passed=True,
        human_approved=True,
        slice_reports=slices,
    )
    assert not result.passed
    assert any(reason.startswith("slice_mean_delta_below_threshold:hard") for reason in result.reasons)


def test_slice_comparison_fails_closed_when_any_item_is_unlabelled():
    from outerloop import compare_slices

    with pytest.raises(ValueError, match="has no slice label"):
        compare_slices(
            [{"item_id": "a", "score": 1.0}],
            [{"item_id": "a", "score": 0.0}],
        )
