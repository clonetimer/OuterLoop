"""Inter-rater agreement diagnostics for fixed, balanced judge panels.

Implements two-way random-effects, absolute-agreement ICC (ICC[2,1] and
ICC[2,k]) for a complete judge-by-anchor matrix. These diagnostics are
descriptive reliability estimates, not proof of construct validity.
"""

from __future__ import annotations

import math
import random
from statistics import mean


def _score(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} must be numeric")
    if not 0 <= value <= 1:
        raise ValueError(f"{label} outside [0,1]")
    return float(value)


def _validate_panel(
    anchor_scores: dict[str, dict[str, float]],
    *,
    min_anchors: int = 3,
    min_judges: int = 3,
) -> tuple[list[str], list[str], list[list[float]]]:
    for name, count in (("min_judges", min_judges), ("min_anchors", min_anchors)):
        if type(count) is not int or count < 3:
            raise ValueError(f"{name} must be an integer of at least 3")
    if not isinstance(anchor_scores, dict) or not anchor_scores:
        raise ValueError("a non-empty judge panel is required")
    if any(not isinstance(j, str) or not j.strip() for j in anchor_scores):
        raise ValueError("judge IDs must be non-empty strings")
    judges = sorted(anchor_scores)
    if len(judges) < min_judges:
        raise ValueError(f"at least {min_judges} judges are required")
    first = anchor_scores[judges[0]]
    if not isinstance(first, dict):
        raise TypeError("each judge must provide an anchor score mapping")
    if any(not isinstance(a, str) or not a.strip() for a in first):
        raise ValueError("anchor IDs must be non-empty strings")
    anchors = sorted(first)
    if len(anchors) < min_anchors:
        raise ValueError(f"at least {min_anchors} anchors are required")
    judge_rows = []
    for judge in judges:
        values = anchor_scores[judge]
        if not isinstance(values, dict) or set(values) != set(anchors):
            raise ValueError("all judges must score the identical fixed anchor set")
        judge_rows.append([_score(values[a], f"judge score {judge}/{a}") for a in anchors])
    # ICC rows are targets/anchors and columns are raters/judges.
    matrix = [
        [judge_rows[judge_index][anchor_index] for judge_index in range(len(judges))]
        for anchor_index in range(len(anchors))
    ]
    return judges, anchors, matrix


def _icc2(matrix: list[list[float]]) -> tuple[float | None, float | None, dict]:
    n, k = len(matrix), len(matrix[0])
    grand = mean(value for row in matrix for value in row)
    row_means = [mean(row) for row in matrix]
    col_means = [mean(matrix[i][j] for i in range(n)) for j in range(k)]
    ss_rows = k * sum((value - grand) ** 2 for value in row_means)
    ss_cols = n * sum((value - grand) ** 2 for value in col_means)
    ss_error = sum(
        (matrix[i][j] - row_means[i] - col_means[j] + grand) ** 2
        for i in range(n) for j in range(k)
    )
    ms_rows = ss_rows / (n - 1)
    ms_cols = ss_cols / (k - 1)
    ms_error = ss_error / ((n - 1) * (k - 1))
    denominator_single = ms_rows + (k - 1) * ms_error + k * (ms_cols - ms_error) / n
    denominator_average = ms_rows + (ms_cols - ms_error) / n
    icc_single = (
        (ms_rows - ms_error) / denominator_single
        if denominator_single > 0 else None
    )
    icc_average = (
        (ms_rows - ms_error) / denominator_average
        if denominator_average > 0 else None
    )
    return icc_single, icc_average, {
        "ms_targets": ms_rows,
        "ms_judges": ms_cols,
        "ms_error": ms_error,
        "n_targets": n,
        "n_judges": k,
    }


def analyze_judge_agreement(
    anchor_scores: dict[str, dict[str, float]],
    *,
    min_anchors: int = 3,
    min_judges: int = 3,
    bootstrap_resamples: int = 0,
    confidence: float = 0.95,
    seed: int = 0,
) -> dict:
    """Report absolute-agreement ICC and pairwise judge bias/error.

    Bootstrap resamples anchors as the sampling unit. A degenerate resample
    with zero variance is recorded as unavailable rather than treated as 1.
    """
    judges, anchors, matrix = _validate_panel(
        anchor_scores, min_anchors=min_anchors, min_judges=min_judges
    )
    if type(bootstrap_resamples) is not int or (bootstrap_resamples and bootstrap_resamples < 200):
        raise ValueError("bootstrap_resamples must be zero or at least 200 (integer)")
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    if not isinstance(confidence, int | float) or not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    icc_single, icc_average, anova = _icc2(matrix)
    pairwise = []
    for i, left in enumerate(judges):
        for j, right in enumerate(judges[i + 1:], i + 1):
            diffs = [row[i] - row[j] for row in matrix]
            pairwise.append({
                "judge_a": left,
                "judge_b": right,
                "mean_bias_a_minus_b": mean(diffs),
                "mae": mean(abs(value) for value in diffs),
                "rmse": math.sqrt(mean(value * value for value in diffs)),
            })
    interval = None
    valid = 0
    if bootstrap_resamples:
        rng = random.Random(seed)
        estimates = []
        for _ in range(bootstrap_resamples):
            indices = [rng.randrange(len(anchors)) for _ in anchors]
            sample = [matrix[index] for index in indices]
            estimate, _, _ = _icc2(sample)
            if estimate is not None and math.isfinite(estimate):
                estimates.append(estimate)
        valid = len(estimates)
        if estimates:
            estimates.sort()
            alpha = (1 - confidence) / 2
            interval = [
                estimates[int(alpha * (valid - 1))],
                estimates[int((1 - alpha) * (valid - 1))],
            ]
    return {
        "schema_version": 1,
        "method": "ICC(2,1)/ICC(2,k), two-way random-effects absolute agreement",
        "n_anchors": len(anchors),
        "n_judges": len(judges),
        "anchor_ids": anchors,
        "judge_ids": judges,
        "icc_2_1": icc_single,
        "icc_2_k": icc_average,
        "anova": anova,
        "pairwise": pairwise,
        "bootstrap": {
            "resamples_requested": bootstrap_resamples,
            "resamples_valid": valid,
            "confidence": confidence,
            "icc_2_1_interval": interval,
            "seed": seed,
        },
        "interpretation": (
            "Descriptive absolute-agreement reliability for this fixed panel; "
            "not construct validity, causal diagnosis, or evidence of model quality."
        ),
    }


__all__ = ["analyze_judge_agreement"]
