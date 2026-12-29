import pytest

from outerloop.gates import GatePolicy, evaluate_gate
from outerloop.paired import PairedReport


def _report(n=4, delta=0.1):
    rows = tuple({
        "item_id": str(index),
        "with": 0.8 + delta,
        "without": 0.8,
        "delta": delta,
        "critical": False,
    } for index in range(n))
    return PairedReport(
        n_pairs=n,
        mean_with=0.8 + delta,
        mean_without=0.8,
        mean_delta=delta,
        improved=n,
        regressed=0,
        unchanged=0,
        per_item=rows,
        median_delta=delta,
        stddev_delta=0.0,
        critical_regressions=0,
    )


def test_release_gate_requires_declared_slices_and_minimum_slice_sample_size():
    report = _report()
    policy = GatePolicy(
        min_pairs=2,
        min_ci_lower=None,
        max_p_value=None,
        required_slices=("easy", "hard"),
        min_slice_pairs=2,
    )
    result = evaluate_gate(
        report,
        policy,
        safety_passed=True,
        human_approved=True,
        slice_reports={"easy": _report(3)},
    )
    assert not result.passed
    assert any(reason.startswith("required_slices_missing:hard") for reason in result.reasons)


def test_release_gate_rejects_underpowered_slice_even_when_mean_is_positive():
    report = _report()
    policy = GatePolicy(
        min_pairs=2,
        min_ci_lower=None,
        max_p_value=None,
        required_slices=("hard",),
        min_slice_pairs=3,
    )
    result = evaluate_gate(
        report,
        policy,
        safety_passed=True,
        human_approved=True,
        slice_reports={"hard": _report(2)},
    )
    assert not result.passed
    assert "insufficient_slice_pairs:hard:2<3" in result.reasons


def test_release_gate_can_require_agent_session_compliance():
    report = _report()
    policy = GatePolicy(
        min_pairs=2,
        min_ci_lower=None,
        max_p_value=None,
        require_agent_session=True,
    )
    missing = evaluate_gate(
        report, policy, safety_passed=True, human_approved=True,
    )
    assert "agent_session_report_missing" in missing.reasons
    failed = evaluate_gate(
        report, policy, safety_passed=True, human_approved=True,
        agent_session_passed=False,
    )
    assert "agent_session_not_compliant" in failed.reasons
    passed = evaluate_gate(
        report, policy, safety_passed=True, human_approved=True,
        agent_session_passed=True,
    )
    assert passed.passed


def test_release_gate_applies_holm_adjusted_slice_significance():
    report = _report(n=12, delta=0.2)
    policy = GatePolicy(
        min_pairs=2,
        min_ci_lower=None,
        max_p_value=None,
        min_slice_pairs=2,
        max_slice_adjusted_p_value=0.0,
    )
    result = evaluate_gate(
        report,
        policy,
        safety_passed=True,
        human_approved=True,
        slice_reports={"reasoning": report},
    )
    assert not result.passed
    assert any(reason.startswith("slice_adjusted_p_value_above_threshold:reasoning") for reason in result.reasons)


def test_release_gate_rejects_invalid_holm_threshold():
    with pytest.raises(ValueError, match="must be in"):
        evaluate_gate(
            _report(),
            GatePolicy(min_ci_lower=None, max_p_value=None, max_slice_adjusted_p_value=1.1),
            safety_passed=True,
            human_approved=True,
        )


def test_holm_slice_gate_fails_closed_for_single_pair_slice():
    overall = _report(n=3, delta=0.2)
    one_pair = PairedReport(
        n_pairs=1,
        mean_with=0.9,
        mean_without=0.8,
        mean_delta=0.1,
        improved=1,
        regressed=0,
        unchanged=0,
        per_item=({"item_id": "one", "with": 0.9, "without": 0.8, "delta": 0.1, "critical": False},),
        median_delta=0.1,
        stddev_delta=0.0,
        critical_regressions=0,
    )
    result = evaluate_gate(
        overall,
        GatePolicy(
            min_pairs=2,
            min_ci_lower=None,
            max_p_value=None,
            max_slice_adjusted_p_value=0.05,
        ),
        safety_passed=True,
        human_approved=True,
        slice_reports={"small": one_pair},
    )
    assert not result.passed
    assert "insufficient_slice_pairs_for_permutation:small" in result.reasons


def test_release_gate_can_require_verified_audit_manifest():
    report = _report()
    policy = GatePolicy(
        min_pairs=2,
        min_ci_lower=None,
        max_p_value=None,
        require_audit_manifest=True,
    )
    missing = evaluate_gate(report, policy, safety_passed=True, human_approved=True)
    assert "audit_manifest_missing" in missing.reasons
    invalid = evaluate_gate(
        report, policy, safety_passed=True, human_approved=True,
        audit_manifest_passed=False,
    )
    assert "audit_manifest_not_verified" in invalid.reasons
    valid = evaluate_gate(
        report, policy, safety_passed=True, human_approved=True,
        audit_manifest_passed=True,
    )
    assert valid.passed


def test_minimum_slice_size_alone_is_enforced():
    policy = GatePolicy(min_pairs=2, min_slice_pairs=3, min_ci_lower=None, max_p_value=None)
    result = evaluate_gate(_report(), policy, safety_passed=True, human_approved=True,
                           slice_reports={"rare": _report(2)})
    assert "insufficient_slice_pairs:rare:2<3" in result.reasons
    missing = evaluate_gate(_report(), policy, safety_passed=True, human_approved=True)
    assert "slice_reports_missing" in missing.reasons


@pytest.mark.parametrize("field", ["min_mean_delta", "max_p_value", "max_regression_fraction"])
def test_nonfinite_policy_thresholds_are_rejected(field):
    with pytest.raises(ValueError, match="finite"):
        evaluate_gate(_report(), GatePolicy(**{field: float("nan")}))
