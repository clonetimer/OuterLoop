import pytest  # noqa: I001

from outerloop.judge_agreement import analyze_judge_agreement


PANEL = {
    "judge-a": {"a1": 0.1, "a2": 0.4, "a3": 0.7, "a4": 0.9},
    "judge-b": {"a1": 0.1, "a2": 0.4, "a3": 0.7, "a4": 0.9},
    "judge-c": {"a1": 0.1, "a2": 0.4, "a3": 0.7, "a4": 0.9},
}


def test_identical_judges_have_perfect_absolute_agreement():
    result = analyze_judge_agreement(PANEL)
    assert result["method"].startswith("ICC(2,1)")
    assert result["n_anchors"] == 4
    assert result["n_judges"] == 3
    assert result["icc_2_1"] == pytest.approx(1.0)
    assert result["icc_2_k"] == pytest.approx(1.0)
    assert all(item["mae"] == pytest.approx(0.0) for item in result["pairwise"])


def test_judge_agreement_bootstrap_is_seeded_and_reports_interval():
    first = analyze_judge_agreement(
        PANEL, bootstrap_resamples=500, seed=17
    )
    second = analyze_judge_agreement(
        PANEL, bootstrap_resamples=500, seed=17
    )
    assert first["bootstrap"] == second["bootstrap"]
    assert first["bootstrap"]["resamples_requested"] == 500
    assert first["bootstrap"]["resamples_valid"] > 0
    assert first["bootstrap"]["icc_2_1_interval"] is not None


def test_judge_agreement_rejects_incomplete_panel_and_non_finite_scores():
    incomplete = dict(PANEL)
    incomplete["judge-c"] = {"a1": 0.1, "a2": 0.4, "a3": 0.7}
    with pytest.raises(ValueError, match="identical fixed anchor set"):
        analyze_judge_agreement(incomplete)

    invalid = {key: dict(value) for key, value in PANEL.items()}
    invalid["judge-a"]["a1"] = float("nan")
    with pytest.raises(ValueError, match="outside"):
        analyze_judge_agreement(invalid)


def test_judge_agreement_requires_three_judges_and_anchors():
    with pytest.raises(ValueError, match="at least 3 judges"):
        analyze_judge_agreement({"judge-a": PANEL["judge-a"], "judge-b": PANEL["judge-b"]})
    with pytest.raises(ValueError, match="at least 3 anchors"):
        analyze_judge_agreement({
            "judge-a": {"a1": 0.1, "a2": 0.2},
            "judge-b": {"a1": 0.1, "a2": 0.2},
            "judge-c": {"a1": 0.1, "a2": 0.2},
        })


def test_judge_agreement_rejects_too_small_bootstrap():
    with pytest.raises(ValueError, match="at least 200"):
        analyze_judge_agreement(PANEL, bootstrap_resamples=100)
