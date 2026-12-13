"""Optional Inspect AI log adapter. Imports Inspect lazily; never re-scores samples."""

from __future__ import annotations

from pathlib import Path


def read_inspect_samples(log_path: str | Path) -> list[dict]:
    """Read per-sample scores through Inspect's public Log File API."""
    try:
        from inspect_ai.log import read_eval_log
    except ImportError as exc:
        raise RuntimeError("Install OuterLoop with pip install outerloop[inspect]") from exc

    log = read_eval_log(str(log_path))
    if log.status != "success":
        raise ValueError(f"Inspect log is not successful: {log.status}")
    output = []
    for sample in log.samples or []:
        if not sample.scores:
            raise ValueError(f"sample has no score: {sample.id}")
        if len(sample.scores) != 1:
            raise ValueError(f"sample must have exactly one score: {sample.id}")
        scorer_name, score = next(iter(sample.scores.items()))
        value = score.value
        if isinstance(value, bool):
            numeric = float(value)
        elif isinstance(value, (int, float)):
            numeric = float(value)
        else:
            raise ValueError(f"non-numeric score for sample {sample.id}: {value!r}")
        output.append({
            "item_id": str(sample.id),
            "score": numeric,
            "verdict": score.answer,
            "scorer": scorer_name,
            "metadata": sample.metadata or {},
        })
    if not output:
        raise ValueError("Inspect log contains no scored samples")
    return output
