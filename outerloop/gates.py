from __future__ import annotations

from dataclasses import dataclass

from .paired import PairedReport


@dataclass(frozen=True)
class GatePolicy:
    min_pairs: int = 30
    min_mean_delta: float = 0.0
    max_regression_fraction: float = 0.10
    require_zero_critical_regressions: bool = True


@dataclass(frozen=True)
class GateResult:
    passed: bool
    reasons: tuple[str, ...]


def evaluate_gate(
    report: PairedReport,
    policy: GatePolicy = GatePolicy(),
    *,
    critical_regressions: int = 0,
    safety_passed: bool = False,
    human_approved: bool = False,
) -> GateResult:
    reasons: list[str] = []
    if report.n_pairs < policy.min_pairs:
        reasons.append(f"insufficient_pairs:{report.n_pairs}<{policy.min_pairs}")
    if report.mean_delta < policy.min_mean_delta:
        reasons.append(f"mean_delta_below_threshold:{report.mean_delta:.6f}")
    regression_fraction = report.regressed / report.n_pairs if report.n_pairs else 1.0
    if regression_fraction > policy.max_regression_fraction:
        reasons.append(f"regression_fraction_exceeded:{regression_fraction:.6f}")
    if policy.require_zero_critical_regressions and critical_regressions:
        reasons.append(f"critical_regressions:{critical_regressions}")
    if not safety_passed:
        reasons.append("safety_not_passed")
    if not human_approved:
        reasons.append("human_approval_missing")
    return GateResult(not reasons, tuple(reasons))
