import pytest

from outerloop.rubric import Rubric, RubricCriterion, score_rubric
from outerloop.rubric_compat import compare_rubric_versions, compare_score_reports


def _rubric(version="1.0.0", weight=0.6):
    return Rubric(
        rubric_id="agent-quality",
        version=version,
        criteria=(
            RubricCriterion("correctness", "Factual correctness", weight, critical=True, minimum_score=0.7),
            RubricCriterion("clarity", "Clarity", 1.0 - weight),
        ),
    )


def _score_report(rubric, scores):
    score = score_rubric(rubric, scores)
    return {
        "rubric_id": score.rubric_id,
        "rubric_version": score.rubric_version,
        "rubric_sha256": score.rubric_sha256,
        "rubric_semantic_sha256": score.rubric_semantic_sha256,
        "rubric_semantics": score.rubric_semantics,
        "normalized_total": score.normalized_total,
        "criterion_scores": score.criterion_scores,
    }


def test_rubric_versions_with_identical_semantics_are_explicitly_comparable():
    first, second = _rubric("1.0.0"), _rubric("1.1.0")
    compatibility = compare_rubric_versions(first, second)
    assert compatibility.status == "version_only"
    assert compatibility.comparable is True
    assert compatibility.left_sha256 != compatibility.right_sha256
    assert compatibility.left_semantic_sha256 == compatibility.right_semantic_sha256

    left = _score_report(first, {"correctness": 0.8, "clarity": 0.9})
    right = _score_report(second, {"correctness": 0.9, "clarity": 0.8})
    with pytest.raises(ValueError, match="explicit version-equivalence"):
        compare_score_reports(left, right)
    result = compare_score_reports(left, right, allow_version_equivalence=True)
    assert result.compatibility.status == "version_only"
    assert result.delta == pytest.approx(0.02)
    assert result.criterion_deltas == {"clarity": pytest.approx(-0.1), "correctness": pytest.approx(0.1)}


def test_rubric_semantic_change_blocks_cross_version_score_comparison():
    first, changed = _rubric("1.0.0"), _rubric("2.0.0", weight=0.7)
    compatibility = compare_rubric_versions(first, changed)
    assert compatibility.status == "incompatible"
    assert "criterion_changed:correctness" in compatibility.changes
    left = _score_report(first, {"correctness": 0.8, "clarity": 0.9})
    right = _score_report(changed, {"correctness": 0.9, "clarity": 0.8})
    with pytest.raises(ValueError, match="different rubric semantics"):
        compare_score_reports(left, right, allow_version_equivalence=True)


def test_rubric_comparison_rejects_missing_provenance_or_changed_criterion_set():
    rubric = _rubric()
    report = _score_report(rubric, {"correctness": 0.8, "clarity": 0.9})
    with pytest.raises(ValueError, match="lacks rubric provenance"):
        compare_score_reports(report, {"normalized_total": 0.8})
    altered = dict(report, criterion_scores={"correctness": 0.8})
    with pytest.raises(ValueError, match="criterion IDs do not match canonical rubric semantics"):
        compare_score_reports(report, altered)


def test_rubric_score_comparison_recomputes_embedded_semantic_fingerprint():
    rubric = _rubric("1.0.0")
    report = _score_report(rubric, {"correctness": 0.8, "clarity": 0.9})
    tampered = dict(report)
    tampered["rubric_semantics"] = dict(report["rubric_semantics"])
    tampered["rubric_semantics"]["score_max"] = 2.0
    with pytest.raises(ValueError, match="canonical rubric semantics"):
        compare_score_reports(report, tampered)
