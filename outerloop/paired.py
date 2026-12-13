from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import mean


@dataclass(frozen=True)
class PairedReport:
    n_pairs: int
    mean_with: float
    mean_without: float
    mean_delta: float
    improved: int
    regressed: int
    unchanged: int
    per_item: tuple[dict, ...]


def compare_rows(with_rows: Iterable[dict], without_rows: Iterable[dict]) -> PairedReport:
    def index(rows: Iterable[dict], arm: str) -> dict[str, float]:
        result: dict[str, float] = {}
        for row in rows:
            item = str(row["item_id"])
            if item in result:
                raise ValueError(f"duplicate {arm} item_id: {item}")
            score = float(row["score"])
            if not 0.0 <= score <= 1.0:
                raise ValueError(f"score outside [0,1]: {item}")
            result[item] = score
        return result

    a, b = index(with_rows, "with"), index(without_rows, "without")
    if not a or set(a) != set(b):
        raise ValueError("paired arms must contain the same non-empty item_id set")
    items = tuple(
        {"item_id": key, "with": a[key], "without": b[key], "delta": a[key] - b[key]}
        for key in sorted(a)
    )
    deltas = [r["delta"] for r in items]
    return PairedReport(
        n_pairs=len(items),
        mean_with=mean(r["with"] for r in items),
        mean_without=mean(r["without"] for r in items),
        mean_delta=mean(deltas),
        improved=sum(d > 0 for d in deltas),
        regressed=sum(d < 0 for d in deltas),
        unchanged=sum(d == 0 for d in deltas),
        per_item=items,
    )


def bootstrap_mean_delta_ci(
    report: PairedReport,
    *,
    confidence: float = 0.95,
    resamples: int = 5000,
    seed: int = 0,
) -> tuple[float, float]:
    """Deterministic paired bootstrap percentile interval for the mean delta."""
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")
    if resamples < 100:
        raise ValueError("resamples must be at least 100")
    deltas = [float(row["delta"]) for row in report.per_item]
    if len(deltas) < 2:
        raise ValueError("at least two pairs are required for an interval")
    rng = random.Random(seed)
    estimates = sorted(
        mean(rng.choices(deltas, k=len(deltas)))
        for _ in range(resamples)
    )
    alpha = (1.0 - confidence) / 2.0
    lower = estimates[int(alpha * (resamples - 1))]
    upper = estimates[int((1.0 - alpha) * (resamples - 1))]
    return lower, upper
