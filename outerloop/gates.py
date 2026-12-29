from __future__ import annotations

import math
from dataclasses import dataclass

from .audit_bundle import holm_adjust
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
    min_slice_mean_delta: float | None = None
    max_slice_regression_fraction: float | None = None
    min_slice_pairs: int = 1
    required_slices: tuple[str, ...] = ()
    require_agent_session: bool = False
    max_slice_adjusted_p_value: float | None = None
    require_audit_manifest: bool = False


@dataclass(frozen=True)
class GateResult:
    passed: bool
    reasons: tuple[str, ...]
    ci_lower: float | None = None
    ci_upper: float | None = None
    p_value: float | None = None
    slice_results: tuple[dict, ...] = ()


def evaluate_gate(
    report: PairedReport,
    policy: GatePolicy = GatePolicy(),
    *,
    critical_regressions: int = 0,
    safety_passed: bool = False,
    human_approved: bool = False,
    slice_reports: dict[str, PairedReport] | None = None,
    agent_session_passed: bool | None = None,
    audit_manifest_passed: bool | None = None,
) -> GateResult:
    reasons: list[str] = []
    for name in ("min_pairs", "min_slice_pairs", "bootstrap_resamples", "permutation_resamples"):
        if type(getattr(policy, name)) is not int:
            raise TypeError(f"{name} must be an integer")
    for name in ("min_mean_delta", "min_r1_mean", "min_ci_lower", "min_slice_mean_delta",
                 "max_regression_fraction", "max_p_value", "max_slice_regression_fraction",
                 "max_slice_adjusted_p_value"):
        value = getattr(policy, name)
        if value is None and name not in {"min_mean_delta", "max_regression_fraction"}:
            continue
        if type(value) not in (float, int) or not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
        if (name.startswith("max_") or name == "min_r1_mean") and not 0 <= value <= 1:
            raise ValueError(f"{name} must be in [0,1]")
    if policy.min_pairs < 1 or policy.min_slice_pairs < 1:
        raise ValueError("minimum pair counts must be positive")
    if len(set(policy.required_slices)) != len(policy.required_slices):
        raise ValueError("required_slices must not contain duplicates")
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
    slice_results: list[dict] = []
    slice_gates_enabled = (
        policy.min_slice_mean_delta is not None
        or policy.max_slice_regression_fraction is not None
        or policy.min_slice_pairs > 1
        or policy.max_slice_adjusted_p_value is not None
        or bool(policy.required_slices)
    )
    if slice_gates_enabled:
        if not slice_reports:
            reasons.append("slice_reports_missing")
        else:
            missing_slices = sorted(set(policy.required_slices) - set(slice_reports))
            if missing_slices:
                reasons.append(f"required_slices_missing:{','.join(missing_slices)}")
            for label, slice_report in sorted(slice_reports.items()):
                if slice_report.n_pairs < policy.min_slice_pairs:
                    reasons.append(
                        f"insufficient_slice_pairs:{label}:{slice_report.n_pairs}<{policy.min_slice_pairs}"
                    )
                slice_regression = (
                    slice_report.regressed / slice_report.n_pairs
                    if slice_report.n_pairs else 1.0
                )
                slice_result = {
                    "slice": label,
                    "n_pairs": slice_report.n_pairs,
                    "mean_delta": slice_report.mean_delta,
                    "regression_fraction": slice_regression,
                    "critical_regressions": slice_report.critical_regressions,
                }
                slice_results.append(slice_result)
                if (
                    policy.min_slice_mean_delta is not None
                    and slice_report.mean_delta < policy.min_slice_mean_delta
                ):
                    reasons.append(f"slice_mean_delta_below_threshold:{label}:{slice_report.mean_delta:.6f}")
                if (
                    policy.max_slice_regression_fraction is not None
                    and slice_regression > policy.max_slice_regression_fraction
                ):
                    reasons.append(f"slice_regression_fraction_exceeded:{label}:{slice_regression:.6f}")
                if policy.require_zero_critical_regressions and slice_report.critical_regressions:
                    reasons.append(f"slice_critical_regressions:{label}:{slice_report.critical_regressions}")
    if slice_reports and policy.max_slice_adjusted_p_value is not None:
        underpowered = [
            label for label, value in slice_reports.items() if value.n_pairs < 2
        ]
        if underpowered:
            reasons.append(
                f"insufficient_slice_pairs_for_permutation:{','.join(sorted(underpowered))}"
            )
        raw_p_values = (
            {
                label: paired_permutation_p_value(value)
                for label, value in slice_reports.items()
            }
            if not underpowered else {}
        )
        adjusted = holm_adjust(raw_p_values) if raw_p_values else {}
        slice_results = [
            item | {"p_value_holm_adjusted": adjusted.get(item["slice"])}
            for item in slice_results
        ]
        for label, adjusted_p in adjusted.items():
            if adjusted_p > policy.max_slice_adjusted_p_value:
                reasons.append(
                    f"slice_adjusted_p_value_above_threshold:{label}:{adjusted_p:.6f}"
                )
    elif policy.max_slice_adjusted_p_value is not None:
        reasons.append("slice_reports_missing_for_adjusted_significance")
    if policy.require_audit_manifest and audit_manifest_passed is not True:
        reasons.append(
            "audit_manifest_missing"
            if audit_manifest_passed is None
            else "audit_manifest_not_verified"
        )
    if policy.require_agent_session and agent_session_passed is not True:
        reasons.append(
            "agent_session_report_missing"
            if agent_session_passed is None
            else "agent_session_not_compliant"
        )
    if not safety_passed:
        reasons.append("safety_not_passed")
    if not human_approved:
        reasons.append("human_approval_missing")
    return GateResult(not reasons, tuple(reasons), ci_lower, ci_upper, p_value, tuple(slice_results))
