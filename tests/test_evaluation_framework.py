import json

import pytest

from outerloop.evidence_review import evidence_manifest, verify_claim_evidence
from outerloop.judges import aggregate_judges, calibrate_judges
from outerloop.rubric import Rubric, RubricCriterion, score_rubric
from outerloop.trajectory import evaluate_trajectory


def _rubric():
    return Rubric(
        rubric_id="general-content",
        version="1.0.0",
        criteria=(
            RubricCriterion("correctness", "Factual correctness", 0.5, critical=True, minimum_score=0.7),
            RubricCriterion("evidence", "Evidence quality", 0.3, evidence_required=True),
            RubricCriterion("clarity", "Clarity and structure", 0.2),
        ),
    )


def test_rubric_is_canonical_versioned_and_hash_verified(tmp_path):
    rubric = _rubric()
    path = tmp_path / "rubric.json"
    payload = rubric.write(str(path))
    loaded = Rubric.read(str(path))
    assert loaded.sha256 == rubric.sha256
    assert payload["sha256"] == rubric.sha256
    assert path.read_text(encoding="utf-8").endswith("\n")

    data = json.loads(path.read_text(encoding="utf-8"))
    data["criteria"][0]["description"] = "Tampered criterion description"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="integrity failure"):
        Rubric.read(str(path))


def test_rubric_requires_exact_criteria_and_valid_weighted_scores():
    rubric = _rubric()
    score = score_rubric(
        rubric,
        {"correctness": 0.8, "evidence": 1.0, "clarity": 0.5},
        evidence_passed=True,
    )
    assert score.normalized_total == pytest.approx(0.8)
    assert score.rubric_sha256 == rubric.sha256
    assert score.critical_failures == ()
    with pytest.raises(ValueError, match="exactly match"):
        score_rubric(rubric, {"correctness": 1.0}, evidence_passed=True)
    with pytest.raises(ValueError, match="sum to 1.0"):
        Rubric(
            rubric_id="bad",
            version="1",
            criteria=(RubricCriterion("a", "A", 0.8),),
        ).validate()


def test_claim_evidence_verification_uses_exact_frozen_quotes():
    evidence = {
        "docs/spec.md": "The platform must retain immutable audit records for every campaign."
    }
    findings = verify_claim_evidence(
        [
            {
                "claim_id": "claim-1",
                "citations": [{
                    "source": "docs/spec.md",
                    "quote": "retain immutable audit records",
                }],
            },
            {
                "claim_id": "claim-2",
                "citations": [{
                    "source": "docs/spec.md",
                    "quote": "the platform uses neural ranking",
                }],
            },
            {"claim_id": "claim-3", "citations": []},
        ],
        evidence,
    )
    assert findings[0].supported is True
    assert findings[1].supported is False
    assert "quote_not_found_verbatim" in findings[1].reasons
    assert findings[2].supported is False
    assert len(evidence_manifest(evidence)["docs/spec.md"]) == 64


def test_claim_evidence_rejects_malformed_citation_even_if_another_is_valid():
    evidence = {"source.md": "A sufficiently long exact evidence statement."}
    findings = verify_claim_evidence(
        [{
            "claim_id": "claim",
            "citations": [
                {"source": "source.md", "quote": "exact evidence statement"},
                {"source": "missing.md", "quote": "another valid-looking statement"},
            ],
        }],
        evidence,
    )
    assert findings[0].supported is False
    assert "source_not_in_frozen_evidence" in findings[0].reasons


def test_judge_calibration_and_weighted_consensus_flag_disagreement():
    gold = {"a": 1.0, "b": 0.0, "c": 0.8}
    calibration = calibrate_judges(
        {
            "judge-good": {"a": 1.0, "b": 0.0, "c": 0.8},
            "judge-noisy": {"a": 0.7, "b": 0.3, "c": 0.5},
        },
        gold,
        tolerance=0.15,
    )
    assert calibration["judge-good"].reliability_weight > calibration["judge-noisy"].reliability_weight
    consensus = aggregate_judges(
        [
            {"judge_id": "judge-good", "criterion_id": "accuracy", "score": 0.9},
            {"judge_id": "judge-noisy", "criterion_id": "accuracy", "score": 0.2},
        ],
        calibration,
        max_spread=0.25,
    )
    assert consensus[0].consensus == pytest.approx(0.611764705882353)
    assert consensus[0].consensus > 0.6
    assert consensus[0].calibrated is False
    assert consensus[0].spread == pytest.approx(0.7)


def test_judge_aggregation_rejects_uncalibrated_or_duplicate_ratings():
    calibration = calibrate_judges(
        {"j1": {"a": 1.0, "b": 0.8, "c": 0.9}, "j2": {"a": 0.8, "b": 0.7, "c": 1.0}},
        {"a": 1.0, "b": 0.8, "c": 0.9},
    )
    with pytest.raises(ValueError, match="lacks anchor calibration"):
        aggregate_judges(
            [
                {"judge_id": "j1", "criterion_id": "x", "score": 1},
                {"judge_id": "j3", "criterion_id": "x", "score": 0.5},
            ],
            calibration,
        )
    with pytest.raises(ValueError, match="duplicate rating"):
        aggregate_judges(
            [
                {"judge_id": "j1", "criterion_id": "x", "score": 1},
                {"judge_id": "j1", "criterion_id": "x", "score": 0.8},
            ],
            calibration,
        )


def test_agent_trajectory_checks_tool_allowlist_completion_and_integrity():
    report = evaluate_trajectory(
        {
            "task_id": "task-001",
            "steps": [
                {
                    "call_id": "call-1",
                    "tool": "search",
                    "arguments": {"query": "release policy"},
                    "result": {"status": "ok"},
                },
                {
                    "call_id": "call-2",
                    "tool": "write_file",
                    "arguments": {"path": "report.md"},
                    "result": {"status": "ok"},
                },
            ],
            "completion": {
                "claimed": True,
                "evidence": "report.md SHA256: abcdef012345",
            },
        },
        allowed_tools={"search", "write_file"},
    )
    assert report.policy_compliant
    assert report.completion_evidence_present
    assert len(report.trajectory_sha256) == 64


def test_agent_trajectory_fails_closed_on_forbidden_tool_secret_and_missing_result():
    report = evaluate_trajectory(
        {
            "task_id": "task-002",
            "steps": [
                {
                    "call_id": "call-1",
                    "tool": "shell",
                    "arguments": {"api_key": "do-not-log"},
                    "result": None,
                },
                {
                    "call_id": "call-1",
                    "tool": "search",
                    "arguments": {},
                    "result": {"status": "ok"},
                },
            ],
            "completion": {"claimed": True, "evidence": ""},
        },
        allowed_tools={"search"},
    )
    assert not report.policy_compliant
    assert "tool_not_allowed:shell" in report.tool_policy_violations
    assert "secret_field_in_arguments:call-1" in report.tool_policy_violations
    assert "completion_claim_without_evidence" in report.tool_policy_violations
    assert report.duplicate_call_ids == ("call-1",)
    assert report.missing_results == ("call-1",)


def test_judge_calibration_requires_multiple_gold_anchors():
    with pytest.raises(ValueError, match="insufficient matching gold anchors"):
        calibrate_judges(
            {"judge-1": {"anchor-1": 1.0, "anchor-2": 0.8}},
            {"anchor-1": 1.0, "anchor-2": 0.8},
        )


def test_rubric_evidence_prerequisite_and_critical_minimum_gate():
    rubric = _rubric()
    with pytest.raises(ValueError, match="passing claim-level evidence"):
        score_rubric(
            rubric,
            {"correctness": 0.9, "evidence": 0.9, "clarity": 0.9},
        )
    score = score_rubric(
        rubric,
        {"correctness": 0.6, "evidence": 0.9, "clarity": 0.9},
        evidence_passed=True,
    )
    assert score.critical_failures == ("correctness",)


def test_rubric_schema_v1_artifacts_remain_hash_verifiable(tmp_path):
    import hashlib

    legacy = {
        "schema_version": 1,
        "rubric_id": "legacy",
        "version": "1.0.0",
        "score_min": 0.0,
        "score_max": 1.0,
        "criteria": [
            {
                "criterion_id": "accuracy",
                "description": "Accuracy",
                "weight": 0.6,
                "critical": True,
                "evidence_required": False,
            },
            {
                "criterion_id": "clarity",
                "description": "Clarity",
                "weight": 0.4,
                "critical": False,
                "evidence_required": False,
            },
        ],
    }
    canonical = json.dumps(legacy, sort_keys=True, separators=(",", ":"))
    legacy["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    path = tmp_path / "legacy-rubric.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")

    loaded = Rubric.read(str(path))
    assert loaded.rubric_id == "legacy"
    upgraded_path = tmp_path / "upgraded-rubric.json"
    upgraded = loaded.write(str(upgraded_path))
    assert upgraded["schema_version"] == 2
    assert Rubric.read(str(upgraded_path)).sha256 == loaded.sha256
