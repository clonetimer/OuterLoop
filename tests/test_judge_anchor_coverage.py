import pytest  # noqa: I001

from outerloop.judges import aggregate_judges, calibrate_judges


GOLD = {"a": 0.9, "b": 0.7, "c": 0.8}
ANCHORS = {
    "judge-1": {"a": 0.9, "b": 0.7, "c": 0.8},
    "judge-2": {"a": 0.8, "b": 0.7, "c": 0.9},
}


def test_judge_calibration_requires_nonempty_judges_and_gold_anchors():
    with pytest.raises(ValueError, match="at least one calibrated judge"):
        calibrate_judges({}, GOLD)
    with pytest.raises(ValueError, match="fixed gold anchors"):
        calibrate_judges(ANCHORS, {"a": 0.9, "b": 0.7})


def test_judges_must_share_exact_fixed_anchor_coverage():
    incomplete = dict(ANCHORS)
    incomplete["judge-2"] = {"a": 0.8, "b": 0.7, "other": 0.9}
    with pytest.raises(ValueError, match="identical fixed gold anchor set"):
        calibrate_judges(incomplete, GOLD)


def test_judge_consensus_rejects_empty_ratings_or_calibration():
    with pytest.raises(ValueError, match="non-empty ratings"):
        aggregate_judges([], {})
    calibration = calibrate_judges(ANCHORS, GOLD)
    with pytest.raises(ValueError, match="non-empty ratings"):
        aggregate_judges([], calibration)


def test_judge_consensus_accepts_calibrated_multi_judge_ratings():
    calibration = calibrate_judges(ANCHORS, GOLD)
    result = aggregate_judges(
        [
            {"judge_id": "judge-1", "criterion_id": "accuracy", "score": 0.9},
            {"judge_id": "judge-2", "criterion_id": "accuracy", "score": 0.8},
        ],
        calibration,
    )
    assert len(result) == 1
    assert result[0].judge_count == 2


def test_judge_calibration_rejects_invalid_anchor_ids_and_forged_weights():
    with pytest.raises(ValueError, match="anchor IDs"):
        calibrate_judges(ANCHORS, {"a": 0.9, "b": 0.7, "": 0.8})

    calibration = calibrate_judges(ANCHORS, GOLD)
    from dataclasses import replace

    forged = dict(calibration)
    forged["judge-1"] = replace(calibration["judge-1"], reliability_weight=float("nan"))
    with pytest.raises(ValueError, match="invalid judge calibration record"):
        aggregate_judges(
            [{"judge_id": "judge-1", "criterion_id": "accuracy", "score": 0.9},
             {"judge_id": "judge-2", "criterion_id": "accuracy", "score": 0.8}],
            forged,
        )
