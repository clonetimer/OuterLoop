"""Task-owned feedback extraction. Four hard rules (one-hand):

1. Do not re-score. Read the source verdicts as they are.
2. Do not truncate model responses.
3. Validate completeness: status, sample count, unique IDs, per-item vs final.
4. Strip duplicate dialogue, few-shot prompts and internal events.

This demo implementation works on a compact JSONL file. A real campaign
replaces this file only -- the shared method never learns the format.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Feedback:
    raw_sha256: str
    rows: list[dict]
    summary: dict


def _compact(row: dict) -> dict:
    allowed = (
        "sample_id",
        "question",
        "reference",
        "response",
        "raw_score",
        "extracted",
        "stop_reason",
        "usage",
    )
    out = {k: row[k] for k in allowed if k in row}
    return out


def extract(path: str | Path, *, expected_ids: list[str] | None = None, expected_status: str = "completed") -> Feedback:
    """Read and validate a per-sample feedback file, without rescoring."""
    raw = Path(path).read_bytes()
    rows = []
    raw_rows = []
    for line_no, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"feedback line {line_no} is not JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"feedback line {line_no} is not an object")
        if row.get("status") not in (None, expected_status):
            raise ValueError(f"feedback line {line_no} has status {row['status']!r}")
        raw_rows.append(row)
        rows.append(_compact(row))

    ids = [r.get("sample_id") for r in rows]
    if not rows:
        raise ValueError("feedback file has no samples")
    if len(ids) != len(set(ids)):
        raise ValueError("feedback sample IDs are not unique")
    if expected_ids is not None and sorted(ids) != sorted(expected_ids):
        raise ValueError("feedback does not cover the expected sample IDs")

    scores = [r.get("raw_score") for r in rows]
    if any(s not in (0, 1, 0.0, 1.0) for s in scores):
        raise ValueError("raw_score must be binary; do not invent scores")
    final = sum(1 for s in scores if s == 1) / len(scores)
    # Read the declared aggregate from the *source* rows: _compact() strips it
    # before it reaches the evidence package, so validating there is vacuous.
    stated = next(
        (r["final_accuracy"] for r in raw_rows if "final_accuracy" in r),
        None,
    )
    if stated is not None and abs(float(stated) - final) > 1e-9:
        raise ValueError(f"per-item verdicts imply {final}, file states {stated}")

    return Feedback(
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        rows=rows,
        summary={
            "n": len(rows),
            "accuracy": final,
            "unique_ids": len(set(ids)),
        },
    )


__all__ = ["Feedback", "extract"]
