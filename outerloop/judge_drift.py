"""Paired judge drift on an unchanged gold anchor set."""

import math
from statistics import mean


def judge_drift(gold: dict, baseline: dict, current: dict, *,
                max_bias_shift: float = 0.1, max_mae_increase: float = 0.05) -> dict:
    if (
        not math.isfinite(max_bias_shift)
        or not math.isfinite(max_mae_increase)
        or not 0 <= max_bias_shift <= 2
        or not 0 <= max_mae_increase <= 1
    ):
        raise ValueError("invalid drift thresholds")
    if len(gold) < 3 or set(gold) != set(baseline) or set(gold) != set(current):
        raise ValueError("identical gold anchor coverage required")
    for scores in (gold, baseline, current):
        if any(not math.isfinite(float(value)) or not 0 <= float(value) <= 1 for value in scores.values()):
            raise ValueError("anchor scores outside [0,1]")
    keys = sorted(gold)
    old = [float(baseline[k]) - float(gold[k]) for k in keys]
    new = [float(current[k]) - float(gold[k]) for k in keys]
    bias_shift = mean(new) - mean(old)
    mae_increase = mean(map(abs, new)) - mean(map(abs, old))
    return {
        "n_anchors": len(keys),
        "baseline_bias": mean(old),
        "current_bias": mean(new),
        "bias_shift": bias_shift,
        "mae_increase": mae_increase,
        "passed": abs(bias_shift) <= max_bias_shift and mae_increase <= max_mae_increase,
        "per_anchor": [
            {"anchor_id": k, "baseline_error": a, "current_error": b}
            for k, a, b in zip(keys, old, new)
        ],
    }
