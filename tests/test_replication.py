import json

import pytest

from outerloop.replication import analyze_replicates, evaluate_replication_gate


def _campaign(delta: float, n: int = 30) -> dict:
    return {"n_pairs": n, "mean_delta": delta}


def test_independent_campaign_replication_is_reproducible():
    reports = [_campaign(0.08), _campaign(0.10), _campaign(0.12), _campaign(0.09)]
    first = analyze_replicates(reports, bootstrap_resamples=2000, permutation_resamples=2000, seed=41)
    second = analyze_replicates(reports, bootstrap_resamples=2000, permutation_resamples=2000, seed=41)
    assert first == second
    assert first.n_campaigns == 4
    assert first.mean_campaign_delta == pytest.approx(0.0975)
    assert first.negative_campaigns == 0
    assert first.ci_lower > 0


def test_replication_gate_rejects_inconsistent_campaign_gains():
    report = analyze_replicates(
        [_campaign(0.2), _campaign(0.15), _campaign(-0.1)],
        bootstrap_resamples=2000,
        permutation_resamples=2000,
        seed=3,
    )
    gate = evaluate_replication_gate(
        report,
        min_campaigns=3,
        max_negative_campaign_fraction=0.0,
        safety_passed=True,
        human_approved=True,
    )
    assert not gate["passed"]
    assert "negative_campaign_fraction_exceeded" in gate["reasons"]


def test_replication_analysis_rejects_single_campaign_and_missing_pairs():
    with pytest.raises(ValueError, match="at least two independent"):
        analyze_replicates([_campaign(0.1)])
    with pytest.raises(ValueError, match="missing paired observations"):
        analyze_replicates([_campaign(0.1), {"mean_delta": 0.2}])


def test_replication_gate_fails_closed_without_safety_and_human_approval():
    report = analyze_replicates(
        [_campaign(0.1), _campaign(0.12), _campaign(0.11)],
        bootstrap_resamples=2000,
        permutation_resamples=2000,
    )
    gate = evaluate_replication_gate(report)
    assert not gate["passed"]
    assert "safety_not_passed" in gate["reasons"]
    assert "human_approval_missing" in gate["reasons"]
