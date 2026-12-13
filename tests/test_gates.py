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
