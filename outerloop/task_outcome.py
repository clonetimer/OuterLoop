"""Verify declared task objectives against host-observed artifact bytes."""

import hashlib
import math
from pathlib import PurePosixPath


def verify_task_outcome(objectives: dict[str, str], artifacts: dict[str, bytes]) -> dict:
    """Match required artifact IDs and expected digests, not assistant claims.

    Exact-byte checks are suitable for deterministic tasks only.
    The objective manifest and observed bytes must come from trusted harness code.
    """
    if not objectives:
        raise ValueError("at least one objective is required")
    findings = []
    for objective, expected in sorted(objectives.items()):
        if (
            not isinstance(objective, str)
            or not objective
            or "\\" in objective
            or PurePosixPath(objective).is_absolute()
            or any(part in {"", ".", ".."} for part in objective.split("/"))
        ):
            raise ValueError("objective IDs must be canonical relative artifact paths")
        if not isinstance(expected, str) or len(expected) != 64:
            raise ValueError("expected SHA-256 required")
        if any(c not in "0123456789abcdef" for c in expected):
            raise ValueError("invalid SHA-256")
        observed = artifacts.get(objective)
        if observed is not None and not isinstance(observed, bytes):
            raise TypeError(f"observed artifact must be bytes: {objective}")
        actual = hashlib.sha256(observed).hexdigest() if observed is not None else None
        findings.append({
            "objective_id": objective,
            "expected_sha256": expected,
            "observed_sha256": actual,
            "passed": actual == expected,
        })
    return {
        "findings": findings,
        "completion_fraction": sum(row["passed"] for row in findings) / len(findings),
        "passed": all(row["passed"] for row in findings),
    }
