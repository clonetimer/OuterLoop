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
