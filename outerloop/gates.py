from __future__ import annotations

from dataclasses import dataclass

from .paired import PairedReport, bootstrap_mean_delta_ci, paired_permutation_p_value


@dataclass(frozen=True)
class GatePolicy:
    min_pairs: int = 30
    min_mean_delta: float = 0.0
    min_r1_mean: float | None = None
    max_regression_fraction: float = 0.10
    require_zero_critical_regressions: bool = True
    min_ci_lower: float | None = 0.0
    bootstrap_resamples: int = 5000
    permutation_resamples: int = 10000
    max_p_value: float | None = 0.05


@dataclass(frozen=True)
class GateResult:
    passed: bool
    reasons: tuple[str, ...]
    ci_lower: float | None = None
    ci_upper: float | None = None
    p_value: float | None = None


def evaluate_gate(
    report: PairedReport,
    policy: GatePolicy = GatePolicy(),
    *,
    critical_regressions: int = 0,
    safety_passed: bool = False,
    human_approved: bool = False,
) -> GateResult:
    reasons: list[str] = []
    ci_lower = ci_upper = p_value = None
    if report.n_pairs < policy.min_pairs:
        reasons.append(f"insufficient_pairs:{report.n_pairs}<{policy.min_pairs}")
    if report.mean_delta < policy.min_mean_delta:
        reasons.append(f"mean_delta_below_threshold:{report.mean_delta:.6f}")
    if policy.min_r1_mean is not None and report.mean_with < policy.min_r1_mean:
        reasons.append(f"r1_absolute_score_below_threshold:{report.mean_with:.6f}<{policy.min_r1_mean:.6f}")
    if policy.min_ci_lower is not None:
        if report.n_pairs < 2:
            reasons.append("insufficient_pairs_for_confidence_interval")
        else:
            ci_lower, ci_upper = bootstrap_mean_delta_ci(
                report, resamples=policy.bootstrap_resamples
            )
            if ci_lower <= policy.min_ci_lower:
                reasons.append(f"confidence_interval_lower_not_above_threshold:{ci_lower:.6f}")
    if policy.max_p_value is not None:
        if report.n_pairs < 2:
            reasons.append("insufficient_pairs_for_permutation_test")
        else:
            p_value = paired_permutation_p_value(
                report, resamples=policy.permutation_resamples
            )
            if p_value > policy.max_p_value:
                reasons.append(f"permutation_p_value_above_threshold:{p_value:.6f}")
    regression_fraction = report.regressed / report.n_pairs if report.n_pairs else 1.0
    if regression_fraction > policy.max_regression_fraction:
        reasons.append(f"regression_fraction_exceeded:{regression_fraction:.6f}")
    detected_critical_regressions = max(critical_regressions, report.critical_regressions)
    if policy.require_zero_critical_regressions and detected_critical_regressions:
        reasons.append(f"critical_regressions:{detected_critical_regressions}")
    if not safety_passed:
        reasons.append("safety_not_passed")
    if not human_approved:
        reasons.append("human_approval_missing")
    return GateResult(not reasons, tuple(reasons), ci_lower, ci_upper, p_value)
