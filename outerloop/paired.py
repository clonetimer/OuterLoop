from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import mean, median, stdev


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
    median_delta: float
    stddev_delta: float
    critical_regressions: int


def compare_rows(with_rows: Iterable[dict], without_rows: Iterable[dict]) -> PairedReport:
    def index(rows: Iterable[dict], arm: str) -> dict[str, tuple[float, bool]]:
        result: dict[str, tuple[float, bool]] = {}
        for row in rows:
            item = str(row["item_id"])
            if item in result:
                raise ValueError(f"duplicate {arm} item_id: {item}")
            score = float(row["score"])
            if not 0.0 <= score <= 1.0:
                raise ValueError(f"score outside [0,1]: {item}")
            metadata = row.get("metadata")
            critical = row.get("critical", metadata.get("critical", False) if isinstance(metadata, dict) else False)
            if not isinstance(critical, bool):
                raise TypeError(f"critical marker must be boolean: {item}")
            result[item] = (score, critical)
        return result

    a, b = index(with_rows, "with"), index(without_rows, "without")
    if not a or set(a) != set(b):
        raise ValueError("paired arms must contain the same non-empty item_id set")
    items = tuple(
        {
            "item_id": key,
            "with": a[key][0],
            "without": b[key][0],
            "delta": a[key][0] - b[key][0],
            "critical": a[key][1] or b[key][1],
        }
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
        median_delta=median(deltas),
        stddev_delta=stdev(deltas) if len(deltas) > 1 else 0.0,
        critical_regressions=sum(row["critical"] and row["delta"] < 0 for row in items),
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


def paired_permutation_p_value(
    report: PairedReport,
    *,
    resamples: int = 10000,
    seed: int = 0,
) -> float:
    """One-sided paired sign-flip permutation p-value for positive mean delta.

    The test assumes exchangeability of paired differences under the null.
    Monte Carlo p-values use the +1 correction and a fixed seed for reproducibility.
    """
    if resamples < 1000:
        raise ValueError("resamples must be at least 1000")
    deltas = [float(row["delta"]) for row in report.per_item]
    if len(deltas) < 2:
        raise ValueError("at least two pairs are required for permutation testing")
    observed = mean(deltas)
    if observed <= 0:
        return 1.0
    rng = random.Random(seed)
    extreme = 0
    for _ in range(resamples):
        permuted = mean(value if rng.getrandbits(1) else -value for value in deltas)
        if permuted >= observed:
            extreme += 1
    return (extreme + 1) / (resamples + 1)


def compare_slices(
    with_rows: Iterable[dict],
    without_rows: Iterable[dict],
    *,
    slice_field: str = "slice",
) -> dict[str, PairedReport]:
    """Compute independent paired reports for every declared evaluation slice.

    Slice labels may be top-level fields or entries in Inspect sample metadata.
    Both arms must contain the same non-empty slice set; no unlabelled sample is
    silently dropped.
    """
    if not slice_field or not isinstance(slice_field, str):
        raise ValueError("slice_field must be a non-empty string")

    def group(rows: Iterable[dict], arm: str) -> dict[str, list[dict]]:
        result: dict[str, list[dict]] = {}
        for row in rows:
            metadata = row.get("metadata")
            value = row.get(slice_field)
            if value is None and isinstance(metadata, dict):
                value = metadata.get(slice_field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{arm} item {row.get('item_id')} has no slice label: {slice_field}")
            result.setdefault(value, []).append(row)
        return result

    with_groups = group(with_rows, "R1")
    without_groups = group(without_rows, "R0")
    if not with_groups or set(with_groups) != set(without_groups):
        raise ValueError("paired arms must contain the same non-empty slice set")
    return {
        label: compare_rows(with_groups[label], without_groups[label])
        for label in sorted(with_groups)
    }
