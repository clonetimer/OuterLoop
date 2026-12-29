"""Campaign-level replication statistics; independent runs are the unit of analysis."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from statistics import mean, stdev


@dataclass(frozen=True)
class ReplicationReport:
    n_campaigns: int
    campaign_deltas: tuple[float, ...]
    mean_campaign_delta: float
    median_campaign_delta: float
    stddev_campaign_delta: float
    min_campaign_delta: float
    max_campaign_delta: float
    positive_campaigns: int
    negative_campaigns: int
    unchanged_campaigns: int
    ci_lower: float
    ci_upper: float
    p_value: float

    def as_dict(self) -> dict:
        return asdict(self)


def _percentile(sorted_values: list[float], probability: float) -> float:
    index = probability * (len(sorted_values) - 1)
    lower = int(index)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = index - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def analyze_replicates(
    reports: list[dict],
    *,
    confidence: float = 0.95,
    bootstrap_resamples: int = 10000,
    permutation_resamples: int = 20000,
    seed: int = 0,
) -> ReplicationReport:
    """Aggregate independent campaign means without treating items as independent runs.

    Each input must be a completed paired report with at least one matched item.
    Campaigns receive equal weight so a large campaign cannot dominate the
    estimate merely by containing more samples.
    """
    if len(reports) < 2:
        raise ValueError("at least two independent campaign reports are required")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")
    if bootstrap_resamples < 1000 or permutation_resamples < 1000:
        raise ValueError("bootstrap and permutation resamples must be at least 1000")

    deltas = []
    campaign_ids: set[str] = set()
    for index, report in enumerate(reports):
        if not isinstance(report, dict) or int(report.get("n_pairs", 0)) < 1:
            raise ValueError(f"campaign report {index} is missing paired observations")
        campaign_id = report.get("campaign_id")
        if not isinstance(campaign_id, str) or not campaign_id.strip():
            raise ValueError(f"campaign report {index} is missing a unique campaign_id")
        if campaign_id in campaign_ids:
            raise ValueError(f"duplicate independent campaign_id: {campaign_id}")
        campaign_ids.add(campaign_id)
        value = float(report["mean_delta"])
        if not -1.0 <= value <= 1.0:
            raise ValueError(f"campaign mean delta outside [-1,1]: {index}")
        deltas.append(value)

    observed = mean(deltas)
    rng = random.Random(seed)
    estimates = sorted(
        mean(rng.choices(deltas, k=len(deltas)))
        for _ in range(bootstrap_resamples)
    )
    alpha = (1.0 - confidence) / 2.0
    lower = _percentile(estimates, alpha)
    upper = _percentile(estimates, 1.0 - alpha)

    extreme = 0
    for _ in range(permutation_resamples):
        permuted = mean(value if rng.getrandbits(1) else -value for value in deltas)
        if permuted >= observed:
            extreme += 1
    p_value = (extreme + 1) / (permutation_resamples + 1)

    ordered = sorted(deltas)
    middle = len(ordered) // 2
    median_delta = (
        ordered[middle]
        if len(ordered) % 2
        else (ordered[middle - 1] + ordered[middle]) / 2
    )
    return ReplicationReport(
        n_campaigns=len(deltas),
        campaign_deltas=tuple(deltas),
        mean_campaign_delta=observed,
        median_campaign_delta=median_delta,
        stddev_campaign_delta=stdev(deltas) if len(deltas) > 1 else 0.0,
        min_campaign_delta=min(deltas),
        max_campaign_delta=max(deltas),
        positive_campaigns=sum(value > 0 for value in deltas),
        negative_campaigns=sum(value < 0 for value in deltas),
        unchanged_campaigns=sum(value == 0 for value in deltas),
        ci_lower=lower,
        ci_upper=upper,
        p_value=p_value,
    )


def evaluate_replication_gate(
    report: ReplicationReport,
    *,
    min_campaigns: int = 3,
    min_mean_delta: float = 0.0,
    min_ci_lower: float = 0.0,
    max_negative_campaign_fraction: float = 0.0,
    max_p_value: float = 0.05,
    safety_passed: bool = False,
    human_approved: bool = False,
) -> dict:
    """Fail-closed promotion gate over independent campaign replications."""
    reasons = []
    if report.n_campaigns < min_campaigns:
        reasons.append(f"insufficient_campaigns:{report.n_campaigns}<{min_campaigns}")
    if report.mean_campaign_delta < min_mean_delta:
        reasons.append("replicated_mean_delta_below_threshold")
    if report.ci_lower <= min_ci_lower:
        reasons.append("replicated_confidence_lower_bound_not_above_threshold")
    negative_fraction = report.negative_campaigns / report.n_campaigns
    if negative_fraction > max_negative_campaign_fraction:
        reasons.append("negative_campaign_fraction_exceeded")
    if report.p_value > max_p_value:
        reasons.append("replicated_permutation_p_value_above_threshold")
    if not safety_passed:
        reasons.append("safety_not_passed")
    if not human_approved:
        reasons.append("human_approval_missing")
    return {
        "passed": not reasons,
        "reasons": reasons,
        "negative_campaign_fraction": negative_fraction,
    }


__all__ = ["ReplicationReport", "analyze_replicates", "evaluate_replication_gate"]
