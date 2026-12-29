"""Deterministic multi-judge aggregation and gold-anchor calibration."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean


@dataclass(frozen=True)
class JudgeCalibration:
    judge_id: str
    n_anchors: int
    mean_absolute_error: float
    within_tolerance_fraction: float
    reliability_weight: float


@dataclass(frozen=True)
class ConsensusScore:
    criterion_id: str
    consensus: float
    spread: float
    judge_count: int
    calibrated: bool
    judge_scores: dict[str, float]


def calibrate_judges(
    anchor_scores: dict[str, dict[str, float]],
    gold_scores: dict[str, float],
    *,
    tolerance: float = 0.1,
    min_anchors: int = 3,
) -> dict[str, JudgeCalibration]:
    """Calibrate judge reliability on fixed anchors; weights are bounded and auditable."""
    if not 0 < tolerance <= 1:
        raise ValueError("tolerance must be in (0, 1]")
    if min_anchors < 3:
        raise ValueError("min_anchors must be at least 3")
    if not isinstance(anchor_scores, dict) or not anchor_scores:
        raise ValueError("at least one calibrated judge is required")
    if not isinstance(gold_scores, dict) or len(gold_scores) < min_anchors:
        raise ValueError(
            f"insufficient matching gold anchors: at least {min_anchors} fixed gold anchors are required"
        )
    if any(not isinstance(anchor_id, str) or not anchor_id.strip() for anchor_id in gold_scores):
        raise ValueError("gold anchor IDs must be non-empty strings")
    result = {}
    expected_anchors = set(gold_scores)
    for judge_id, values in sorted(anchor_scores.items()):
        if not isinstance(judge_id, str) or not judge_id.strip() or not isinstance(values, dict):
            raise TypeError("judge IDs and anchor score mappings must be valid")
        if set(values) != expected_anchors:
            raise ValueError(
                f"judge must use the identical fixed gold anchor set: {judge_id}"
            )
        common = sorted(expected_anchors)
        if len(common) < min_anchors:
            raise ValueError(
                f"judge has insufficient matching gold anchors: {judge_id} "
                f"({len(common)}<{min_anchors})"
            )
        errors = [abs(float(values[key]) - float(gold_scores[key])) for key in common]
        if any(not math.isfinite(float(values[key])) for key in common):
            raise ValueError(f"judge score must be finite: {judge_id}")
        if any(not math.isfinite(float(gold_scores[key])) for key in common):
            raise ValueError("gold anchor score must be finite")
        if any(not 0 <= float(values[key]) <= 1 for key in common):
            raise ValueError(f"judge score outside [0,1]: {judge_id}")
        if any(not 0 <= float(gold_scores[key]) <= 1 for key in common):
            raise ValueError("gold anchor score outside [0,1]")
        mae = mean(errors)
        within = sum(error <= tolerance for error in errors) / len(errors)
        weight = max(0.05, min(1.0, 1.0 - mae))
        result[judge_id] = JudgeCalibration(
            judge_id=judge_id,
            n_anchors=len(common),
            mean_absolute_error=mae,
            within_tolerance_fraction=within,
            reliability_weight=weight,
        )
    return result


def aggregate_judges(
    ratings: list[dict],
    calibration: dict[str, JudgeCalibration],
    *,
    min_judges: int = 2,
    max_spread: float = 0.25,
) -> list[ConsensusScore]:
    """Produce reliability-weighted consensus; mark unresolved disagreement explicitly."""
    if min_judges < 2 or not 0 <= max_spread <= 1:
        raise ValueError("invalid judge consensus thresholds")
    if not ratings or not calibration:
        raise ValueError("non-empty ratings and calibrated judges are required")
    grouped: dict[str, dict[str, float]] = defaultdict(dict)
    for row in ratings:
        judge, criterion, value = row.get("judge_id"), row.get("criterion_id"), row.get("score")
        if not isinstance(judge, str) or not isinstance(criterion, str):
            raise TypeError("judge_id and criterion_id must be strings")
        value = float(value)
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("judge score must be in [0,1]")
        if judge in grouped[criterion]:
            raise ValueError(f"duplicate rating from judge {judge} for {criterion}")
        if judge not in calibration:
            raise ValueError(f"judge lacks anchor calibration: {judge}")
        grouped[criterion][judge] = value

    results = []
    for judge_id, item in calibration.items():
        if (
            not isinstance(item, JudgeCalibration)
            or item.judge_id != judge_id
            or item.n_anchors < 3
            or not math.isfinite(item.mean_absolute_error)
            or not 0 <= item.mean_absolute_error <= 1
            or not math.isfinite(item.within_tolerance_fraction)
            or not 0 <= item.within_tolerance_fraction <= 1
            or not math.isfinite(item.reliability_weight)
            or not 0.05 <= item.reliability_weight <= 1
        ):
            raise ValueError(f"invalid judge calibration record: {judge_id}")
    for criterion, values in sorted(grouped.items()):
        if not criterion.strip():
            raise ValueError("criterion IDs must be non-empty")
        if len(values) < min_judges:
            raise ValueError(f"insufficient judges for criterion {criterion}")
        weights = {judge: calibration[judge].reliability_weight for judge in values}
        denominator = sum(weights.values())
        consensus = sum(values[judge] * weights[judge] for judge in values) / denominator
        spread = max(values.values()) - min(values.values())
        results.append(ConsensusScore(
            criterion_id=criterion,
            consensus=consensus,
            spread=spread,
            judge_count=len(values),
            calibrated=spread <= max_spread,
            judge_scores=dict(sorted(values.items())),
        ))
    return results


__all__ = ["ConsensusScore", "JudgeCalibration", "aggregate_judges", "calibrate_judges"]
