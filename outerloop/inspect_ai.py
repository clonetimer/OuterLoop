"""Optional Inspect AI log adapter. Imports Inspect lazily; never re-scores samples."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path


def read_inspect_samples(
    log_path: str | Path,
    *,
    score_to_float: Callable[[object], float] | None = None,
) -> list[dict]:
    """Read per-sample scores through Inspect's public Log File API."""
    try:
        from inspect_ai.log import read_eval_log
        from inspect_ai.scorer import value_to_float
    except ImportError as exc:
        raise RuntimeError("Install OuterLoop with pip install outerloop[inspect]") from exc

    converter = score_to_float or value_to_float()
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
        if score_to_float is None and not _is_standard_inspect_value(value):
            raise TypeError(
                f"custom Inspect score value requires an explicit score_to_float mapping: {value!r}"
            )
        numeric = float(converter(value))
        if not math.isfinite(numeric) or not 0.0 <= numeric <= 1.0:
            raise ValueError(f"mapped score outside [0, 1] for sample {sample.id}: {numeric}")
        output.append({
            "item_id": str(sample.id),
            "score": numeric,
            "raw_score": value,
            "verdict": score.answer,
            "scorer": scorer_name,
            "metadata": sample.metadata or {},
        })
    if not output:
        raise ValueError("Inspect log contains no scored samples")
    return output


def with_external_instructions(solver, instructions: str):
    """Prepend versioned external instructions to an existing Inspect solver chain.

    The caller keeps the task, scorer, model, and Harness code fixed; only the
    supplied external instruction text changes between R0 and R1.
    """
    if not isinstance(instructions, str) or not instructions.strip():
        raise ValueError("external instructions must be non-empty text")
    try:
        from inspect_ai.solver import system_message
    except ImportError as exc:
        raise RuntimeError("Install OuterLoop with pip install outerloop[inspect]") from exc
    if solver is None:
        raise ValueError("an explicit base solver is required")
    chain = list(solver) if isinstance(solver, (list, tuple)) else [solver]
    return [system_message(instructions), *chain]


def _is_standard_inspect_value(value: object) -> bool:
    """Recognize values supported by Inspect's default value_to_float mapping."""
    if isinstance(value, bool):
        return True
    if isinstance(value, int | float):
        return math.isfinite(float(value))
    if isinstance(value, str):
        token = value.strip().upper()
        if token in {"C", "I", "P", "N", "YES", "NO", "TRUE", "FALSE"}:
            return True
        try:
            return math.isfinite(float(token))
        except ValueError:
            return False
    return False
