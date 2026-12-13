import hashlib
import hashlib
import json

import pytest

from outerloop.cli import main


def test_cli_compare_writes_auditable_gate_report(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r0 = tmp_path / "r0.json"
    output = tmp_path / "report.json"
    r1.write_text(
        json.dumps([{"item_id": str(i), "score": 1.0} for i in range(30)]),
        encoding="utf-8",
    )
    r0.write_text(
        json.dumps([{"item_id": str(i), "score": 0.9} for i in range(30)]),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop", "compare",
            "--r1", str(r1),
            "--r0", str(r0),
            "--output", str(output),
            "--safety-passed",
            "--approval-record", "human-review-001",
            "--campaign-id", "campaign-cli-001",
        ],
    )
    assert main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["paired_report"]["n_pairs"] == 30
    assert report["campaign_id"] == "campaign-cli-001"
    assert report["gate"]["passed"] is True
    assert report["approval_record"] == "human-review-001"


def test_cli_compare_fails_closed_without_safety_and_approval(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r0 = tmp_path / "r0.json"
    output = tmp_path / "report.json"
    r1.write_text(json.dumps([{"item_id": str(i), "score": 1.0} for i in range(30)]))
    r0.write_text(json.dumps([{"item_id": str(i), "score": 0.9} for i in range(30)]))
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "compare", "--r1", str(r1), "--r0", str(r0), "--output", str(output)],
    )
    assert main() == 3
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["gate"]["passed"] is False
    assert "safety_not_passed" in report["gate"]["reasons"]
    assert "human_approval_missing" in report["gate"]["reasons"]


def test_cli_compare_writes_slice_reports_and_enforces_slice_gates(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r0 = tmp_path / "r0.json"
    output = tmp_path / "report.json"
    r1_rows = [
        {"item_id": "easy-1", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "easy-2", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "hard-1", "score": 0.0, "metadata": {"slice": "hard"}},
    ]
    r0_rows = [
        {"item_id": "easy-1", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "easy-2", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "hard-1", "score": 0.5, "metadata": {"slice": "hard"}},
    ]
    r1.write_text(json.dumps(r1_rows), encoding="utf-8")
    r0.write_text(json.dumps(r0_rows), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop", "compare", "--r1", str(r1), "--r0", str(r0),
            "--output", str(output), "--slice-field", "slice",
            "--min-slice-mean-delta", "0",
            "--safety-passed", "--approval-record", "review-1",
        ],
    )
    assert main() == 3
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["slice_reports"]["hard"]["mean_delta"] == -0.5
    assert any(reason.startswith("slice_mean_delta_below_threshold:hard") for reason in payload["gate"]["reasons"])


def test_cli_replicate_aggregates_multiple_campaign_reports(tmp_path, monkeypatch):
    paths = []
    for index, delta in enumerate((0.1, 0.12, 0.11, 0.09, 0.13)):
        path = tmp_path / f"campaign-{index}.json"
        path.write_text(
            json.dumps({"campaign_id": f"run-{index}", "paired_report": {"n_pairs": 30, "mean_delta": delta}}),
            encoding="utf-8",
        )
        paths.append(path)
    output = tmp_path / "replication.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop", "replicate", "--reports", *map(str, paths),
            "--output", str(output), "--safety-passed",
            "--approval-record", "replication-review-1",
        ],
    )
    assert main() == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["replication_report"]["n_campaigns"] == 5
    assert payload["gate"]["passed"] is True


def test_cli_rubric_score_and_evidence_check_are_offline(tmp_path, monkeypatch):
    from outerloop.rubric import Rubric, RubricCriterion

    rubric_path = tmp_path / "rubric.json"
    Rubric(
        rubric_id="offline",
        version="1.0",
        criteria=(
            RubricCriterion("accuracy", "Accuracy", 0.6),
            RubricCriterion("evidence", "Evidence", 0.4, evidence_required=True),
        ),
    ).write(str(rubric_path))
    scores_path = tmp_path / "scores.json"
    scores_path.write_text(json.dumps({"accuracy": 0.9, "evidence": 0.8}), encoding="utf-8")
    score_output = tmp_path / "score-report.json"
    evidence_report = tmp_path / "evidence-report.json"
    evidence_report.write_text(json.dumps({"passed": True}), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "rubric-score", "--rubric", str(rubric_path),
         "--scores", str(scores_path), "--output", str(score_output),
         "--evidence-report", str(evidence_report)],
    )
    assert main() == 0
    assert json.loads(score_output.read_text())["normalized_total"] == pytest.approx(0.86)
    assert json.loads(score_output.read_text())["passed"] is True

    evidence_input = tmp_path / "evidence-input.json"
    evidence_input.write_text(json.dumps({
        "evidence": {"spec.md": "The platform stores immutable campaign records."},
        "claims": [{
            "claim_id": "claim-1",
            "citations": [{"source": "spec.md", "quote": "immutable campaign records"}],
        }],
    }), encoding="utf-8")
    evidence_output = tmp_path / "evidence-report.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "evidence-check", "--input", str(evidence_input),
         "--output", str(evidence_output)],
    )
    assert main() == 0
    assert json.loads(evidence_output.read_text())["passed"] is True


def test_cli_evidence_check_returns_rejection_for_unsupported_claim(tmp_path, monkeypatch):
    source = tmp_path / "claims.json"
    source.write_text(json.dumps({
        "evidence": {"source.md": "Only a verifiable source sentence exists."},
        "claims": [{
            "claim_id": "unsupported",
            "citations": [{"source": "source.md", "quote": "fabricated unsupported sentence"}],
        }],
    }), encoding="utf-8")
    output = tmp_path / "report.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "evidence-check", "--input", str(source), "--output", str(output)],
    )
    assert main() == 3
    assert json.loads(output.read_text())["passed"] is False


def test_cli_trajectory_check_and_judge_consensus(tmp_path, monkeypatch):
    trajectory_path = tmp_path / "trajectory.json"
    trajectory_path.write_text(json.dumps({
        "task_id": "agent-1",
        "steps": [{
            "call_id": "call-1", "tool": "search", "arguments": {},
            "result": {"status": "ok"},
        }],
        "completion": {"claimed": True, "evidence": "result artifact sha256: 12345678"},
    }), encoding="utf-8")
    trajectory_output = tmp_path / "trajectory-report.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "trajectory-check", "--input", str(trajectory_path),
         "--allowed-tools", "search", "--output", str(trajectory_output)],
    )
    assert main() == 0
    assert json.loads(trajectory_output.read_text())["policy_compliant"] is True

    judge_path = tmp_path / "judges.json"
    judge_path.write_text(json.dumps({
        "gold_scores": {"a": 1, "b": 0, "c": 0.5},
        "anchor_scores": {
            "j1": {"a": 1, "b": 0, "c": 0.5},
            "j2": {"a": 0.9, "b": 0.1, "c": 0.5},
        },
        "ratings": [
            {"judge_id": "j1", "criterion_id": "accuracy", "score": 0.9},
            {"judge_id": "j2", "criterion_id": "accuracy", "score": 0.8},
        ],
    }), encoding="utf-8")
    judge_output = tmp_path / "judge-report.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "judge-consensus", "--input", str(judge_path),
         "--output", str(judge_output)],
    )
    assert main() == 0
    assert json.loads(judge_output.read_text())["passed"] is True

def test_cli_rubric_compare_requires_explicit_semantic_equivalence(tmp_path, monkeypatch):
    from outerloop.rubric import Rubric, RubricCriterion, score_rubric

    def report(version, accuracy):
        rubric = Rubric(
            rubric_id="cli-rubric",
            version=version,
            criteria=(
                RubricCriterion("accuracy", "Accuracy", 0.7),
                RubricCriterion("clarity", "Clarity", 0.3),
            ),
        )
        result = score_rubric(rubric, {"accuracy": accuracy, "clarity": 0.8})
        return {
            "rubric_id": result.rubric_id,
            "rubric_version": result.rubric_version,
            "rubric_sha256": result.rubric_sha256,
            "rubric_semantic_sha256": result.rubric_semantic_sha256,
            "rubric_semantics": result.rubric_semantics,
            "normalized_total": result.normalized_total,
            "criterion_scores": result.criterion_scores,
        }

    left, right = tmp_path / "left.json", tmp_path / "right.json"
    left.write_text(json.dumps(report("1.0.0", 0.7)), encoding="utf-8")
    right.write_text(json.dumps(report("1.1.0", 0.9)), encoding="utf-8")
    output = tmp_path / "rubric-compare.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "rubric-compare", "--left", str(left), "--right", str(right),
         "--allow-version-equivalence", "--output", str(output)],
    )
    assert main() == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert payload["comparison"]["delta"] > 0


def test_cli_agent_session_check_reports_multi_turn_trace(tmp_path, monkeypatch):
    import hashlib

    def sha(value):
        return hashlib.sha256(value.encode()).hexdigest()

    turn = {
        "turn_index": 1,
        "turn_id": "turn-1",
        "user_input": "Find the deployment policy.",
        "context_hash_before": sha("before"),
        "context_hash_after": sha("after"),
        "events": [
            {"type": "tool_call", "call_id": "call-1", "tool": "search", "arguments": {}},
            {"type": "tool_result", "call_id": "call-1", "result": {"status": "ok"}},
        ],
        "assistant_response": "The deployment policy is documented.",
        "status": "completed",
    }
    source = tmp_path / "session.json"
    source.write_text(json.dumps({
        "session_id": "session-cli",
        "turns": [turn],
        "completion": {"claimed": True, "evidence": "policy.md#deployment"},
    }), encoding="utf-8")
    output = tmp_path / "session-report.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "agent-session-check", "--input", str(source),
         "--allowed-tools", "search", "--output", str(output)],
    )
    assert main() == 0
    assert json.loads(output.read_text(encoding="utf-8"))["session_compliant"] is True


def test_cli_compare_fails_when_required_slice_is_absent(tmp_path, monkeypatch):
    r1, r0, output = tmp_path / "r1.json", tmp_path / "r0.json", tmp_path / "report.json"
    r1.write_text(json.dumps([
        {"item_id": "1", "score": 0.9, "metadata": {"slice": "easy"}},
        {"item_id": "2", "score": 0.9, "metadata": {"slice": "easy"}},
    ]), encoding="utf-8")
    r0.write_text(json.dumps([
        {"item_id": "1", "score": 0.8, "metadata": {"slice": "easy"}},
        {"item_id": "2", "score": 0.8, "metadata": {"slice": "easy"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "compare", "--r1", str(r1), "--r0", str(r0),
         "--output", str(output), "--slice-field", "slice",
         "--required-slices", "easy", "hard", "--min-slice-pairs", "2",
         "--safety-passed", "--approval-record", "review-1"],
    )
    assert main() == 3
    reasons = json.loads(output.read_text(encoding="utf-8"))["gate"]["reasons"]
    assert any(reason.startswith("required_slices_missing:hard") for reason in reasons)


def test_cli_compare_can_require_agent_session_audit(tmp_path, monkeypatch):
    r1, r0, output = tmp_path / "r1.json", tmp_path / "r0.json", tmp_path / "report.json"
    r1.write_text(json.dumps([{"item_id": str(i), "score": 1.0} for i in range(30)]), encoding="utf-8")
    r0.write_text(json.dumps([{"item_id": str(i), "score": 0.9} for i in range(30)]), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "compare", "--r1", str(r1), "--r0", str(r0), "--output", str(output),
         "--require-agent-session", "--safety-passed", "--approval-record", "review-agent-1"],
    )
    assert main() == 3
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert "agent_session_report_missing" in payload["gate"]["reasons"]


def test_cli_compare_blocks_noncompliant_agent_session_report(tmp_path, monkeypatch):
    r1, r0, output = tmp_path / "r1.json", tmp_path / "r0.json", tmp_path / "report.json"
    r1.write_text(json.dumps([{"item_id": str(i), "score": 1.0} for i in range(30)]), encoding="utf-8")
    r0.write_text(json.dumps([{"item_id": str(i), "score": 0.9} for i in range(30)]), encoding="utf-8")
    session_report = tmp_path / "session.json"
    session_report.write_text(json.dumps({"session_compliant": False}), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "compare", "--r1", str(r1), "--r0", str(r0), "--output", str(output),
         "--agent-session-report", str(session_report), "--safety-passed",
         "--approval-record", "review-agent-2"],
    )
    assert main() == 3
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert "agent_session_not_compliant" in payload["gate"]["reasons"]
    assert payload["agent_session_compliant"] is False
    assert len(payload["agent_session_sha256"]) == 64


def test_cli_judge_drift_and_task_outcome_check(tmp_path, monkeypatch):
    anchors = tmp_path / "anchors.json"
    anchors.write_text(json.dumps({
        "gold_scores": {"a": 0.2, "b": 0.4, "c": 0.6},
        "baseline_scores": {"a": 0.2, "b": 0.4, "c": 0.6},
        "current_scores": {"a": 0.2, "b": 0.4, "c": 0.6},
    }), encoding="utf-8")
    drift_output = tmp_path / "drift.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "judge-drift", "--input", str(anchors), "--output", str(drift_output)],
    )
    assert main() == 0
    assert json.loads(drift_output.read_text())["passed"] is True

    artifact_dir = tmp_path / "artifacts"
    artifact_dir.mkdir()
    (artifact_dir / "result.bin").write_bytes(b"expected")
    objectives = tmp_path / "objectives.json"
    objectives.write_text(json.dumps({
        "objectives": {"result.bin": hashlib.sha256(b"expected").hexdigest()}
    }), encoding="utf-8")
    outcome_output = tmp_path / "outcome.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "task-outcome-check", "--input", str(objectives),
         "--artifacts-dir", str(artifact_dir), "--output", str(outcome_output)],
    )
    assert main() == 0
    assert json.loads(outcome_output.read_text())["passed"] is True


def test_cli_audit_manifest_create_verify_and_output_separation(tmp_path, monkeypatch):
    artifacts = tmp_path / "audit-input"
    artifacts.mkdir()
    (artifacts / "report.json").write_text("{}", encoding="utf-8")
    manifest_path = tmp_path / "manifest.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(manifest_path)],
    )
    assert main() == 0
    manifest = json.loads(manifest_path.read_text())["sha256"]

    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps(manifest), encoding="utf-8")
    verify_output = tmp_path / "verify.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--expected", str(expected), "--output", str(verify_output)],
    )
    assert main() == 0
    assert json.loads(verify_output.read_text())["passed"] is True

    nested_output = artifacts / "manifest.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(nested_output)],
    )
    with pytest.raises(ValueError, match="outside the inventoried"):
        main()


def test_cli_judge_drift_and_task_outcome_check(tmp_path, monkeypatch):
    anchors = tmp_path / "anchors.json"
    anchors.write_text(json.dumps({
        "gold_scores": {"a": 0.2, "b": 0.4, "c": 0.6},
        "baseline_scores": {"a": 0.2, "b": 0.4, "c": 0.6},
        "current_scores": {"a": 0.2, "b": 0.4, "c": 0.6},
    }), encoding="utf-8")
    drift_output = tmp_path / "drift.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "judge-drift", "--input", str(anchors), "--output", str(drift_output)],
    )
    assert main() == 0
    assert json.loads(drift_output.read_text())["passed"] is True

    artifact_dir = tmp_path / "artifacts"
    artifact_dir.mkdir()
    (artifact_dir / "result.bin").write_bytes(b"expected")
    objectives = tmp_path / "objectives.json"
    objectives.write_text(json.dumps({
        "objectives": {"result.bin": hashlib.sha256(b"expected").hexdigest()}
    }), encoding="utf-8")
    outcome_output = tmp_path / "outcome.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "task-outcome-check", "--input", str(objectives),
         "--artifacts-dir", str(artifact_dir), "--output", str(outcome_output)],
    )
    assert main() == 0
    assert json.loads(outcome_output.read_text())["passed"] is True


def test_cli_audit_manifest_create_verify_and_output_separation(tmp_path, monkeypatch):
    artifacts = tmp_path / "audit-input"
    artifacts.mkdir()
    (artifacts / "report.json").write_text("{}", encoding="utf-8")
    manifest_path = tmp_path / "manifest.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(manifest_path)],
    )
    assert main() == 0
    manifest = json.loads(manifest_path.read_text())["sha256"]

    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps(manifest), encoding="utf-8")
    verify_output = tmp_path / "verify.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--expected", str(expected), "--output", str(verify_output)],
    )
    assert main() == 0
    assert json.loads(verify_output.read_text())["passed"] is True

    nested_output = artifacts / "manifest.json"
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(nested_output)],
    )
    with pytest.raises(ValueError, match="outside the inventoried"):
        main()
