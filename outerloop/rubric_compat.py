"""Explicit comparability checks for scores produced under rubric versions."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass

from .rubric import Rubric


@dataclass(frozen=True)
class RubricCompatibility:
    rubric_id: str
    left_version: str
    right_version: str
    left_sha256: str
    right_sha256: str
    left_semantic_sha256: str
    right_semantic_sha256: str
    status: str
    changes: tuple[str, ...]
    comparable: bool


@dataclass(frozen=True)
class ScoreComparison:
    compatibility: RubricCompatibility
    left_score: float
    right_score: float
    delta: float
    criterion_deltas: dict[str, float]


def _semantic_payload(rubric: Rubric) -> dict:
    rubric.validate()
    return {
        "rubric_id": rubric.rubric_id,
        "score_min": rubric.score_min,
        "score_max": rubric.score_max,
        "criteria": [
            asdict(item)
            for item in sorted(rubric.criteria, key=lambda value: value.criterion_id)
        ],
    }


def _digest(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compare_rubric_versions(left: Rubric, right: Rubric) -> RubricCompatibility:
    """Classify exact, version-only, or semantic changes without guessing equivalence."""
    left_payload, right_payload = _semantic_payload(left), _semantic_payload(right)
    if left.rubric_id != right.rubric_id:
        changes = ("rubric_id_changed",)
        status = "incompatible"
    else:
        changes_list = []
        if left.score_min != right.score_min or left.score_max != right.score_max:
            changes_list.append("score_bounds_changed")
        left_criteria = {item["criterion_id"]: item for item in left_payload["criteria"]}
        right_criteria = {item["criterion_id"]: item for item in right_payload["criteria"]}
        if set(left_criteria) != set(right_criteria):
            changes_list.append("criterion_set_changed")
        for criterion_id in sorted(set(left_criteria) & set(right_criteria)):
            if left_criteria[criterion_id] != right_criteria[criterion_id]:
                changes_list.append(f"criterion_changed:{criterion_id}")
        changes = tuple(changes_list)
        status = "incompatible" if changes else (
            "identical" if left.sha256 == right.sha256 else "version_only"
        )
    left_semantic, right_semantic = _digest(left_payload), _digest(right_payload)
    return RubricCompatibility(
        rubric_id=left.rubric_id if left.rubric_id == right.rubric_id else "",
        left_version=left.version,
        right_version=right.version,
        left_sha256=left.sha256,
        right_sha256=right.sha256,
        left_semantic_sha256=left_semantic,
        right_semantic_sha256=right_semantic,
        status=status,
        changes=changes,
        comparable=status in {"identical", "version_only"},
    )


def compare_score_reports(
    left: dict,
    right: dict,
    *,
    allow_version_equivalence: bool = False,
) -> ScoreComparison:
    """Compare historical score reports only when rubric semantics are proven equal.

    Cross-version comparison is opt-in. A changed criterion description, weight,
    critical floor, evidence requirement, criterion set, or score range blocks it.
    """
    required = {
        "rubric_id", "rubric_version", "rubric_sha256",
        "rubric_semantic_sha256", "rubric_semantics", "criterion_scores",
    }
    for label, report in (("left", left), ("right", right)):
        if not isinstance(report, dict) or not required.issubset(report):
            raise ValueError(f"{label} score report lacks rubric provenance")
        if not isinstance(report["criterion_scores"], dict):
            raise TypeError(f"{label} criterion_scores must be an object")
        if not isinstance(report["rubric_id"], str) or not report["rubric_id"].strip():
            raise ValueError(f"{label} rubric_id is required")
        if not isinstance(report["rubric_version"], str) or not report["rubric_version"].strip():
            raise ValueError(f"{label} rubric_version is required")
        if not isinstance(report["rubric_sha256"], str) or len(report["rubric_sha256"]) != 64:
            raise ValueError(f"{label} rubric_sha256 must be a SHA-256 hex digest")
        for criterion_id, value in report["criterion_scores"].items():
            if not isinstance(criterion_id, str) or not math.isfinite(float(value)):
                raise ValueError(f"{label} contains invalid criterion score")
        if not math.isfinite(float(report.get("normalized_total", float("nan")))):
            raise ValueError(f"{label} normalized_total must be finite")
        semantics = report["rubric_semantics"]
        if not isinstance(semantics, dict) or _digest(semantics) != report["rubric_semantic_sha256"]:
            raise ValueError(f"{label} canonical rubric semantics do not match their fingerprint")
        if semantics.get("rubric_id") != report["rubric_id"]:
            raise ValueError(f"{label} semantic rubric payload does not match rubric_id")
        criteria = semantics.get("criteria")
        if not isinstance(criteria, list):
            raise ValueError(f"{label} semantic rubric payload has no criteria list")
        criterion_ids = {
            item.get("criterion_id") for item in criteria if isinstance(item, dict)
        }
        if criterion_ids != set(report["criterion_scores"]):
            raise ValueError(f"{label} score criterion IDs do not match canonical rubric semantics")
        score_min, score_max = semantics.get("score_min"), semantics.get("score_max")
        if not isinstance(score_min, (int, float)) or not isinstance(score_max, (int, float)) or score_max <= score_min:
            raise ValueError(f"{label} semantic rubric score bounds are invalid")
        if not 0.0 <= float(report["normalized_total"]) <= 1.0:
            raise ValueError(f"{label} normalized_total must be in [0,1]")
        for criterion_id, value in report["criterion_scores"].items():
            if not score_min <= float(value) <= score_max:
                raise ValueError(f"{label} criterion score outside rubric bounds: {criterion_id}")

    if left["rubric_id"] != right["rubric_id"]:
        raise ValueError("score reports use different rubric IDs")
    if left["rubric_semantics"] != right["rubric_semantics"]:
        raise ValueError("score reports have different rubric semantics")
    if left["rubric_sha256"] != right["rubric_sha256"] and not allow_version_equivalence:
        raise ValueError("rubric hashes differ; explicit version-equivalence approval is required")
    if left["rubric_semantic_sha256"] != right["rubric_semantic_sha256"]:
        raise ValueError("score reports have different rubric semantic fingerprints")
        if left_semantics.get("rubric_id") != left["rubric_id"]:
            raise ValueError("left semantic rubric payload does not match rubric_id")
        semantic_criterion_ids = {
            item.get("criterion_id") for item in left_semantics.get("criteria", [])
            if isinstance(item, dict)
        }
        if semantic_criterion_ids != set(left["criterion_scores"]):
            raise ValueError("score criterion IDs do not match canonical rubric semantics")
    if set(left["criterion_scores"]) != set(right["criterion_scores"]):
        raise ValueError("score reports have different criterion sets")

    criterion_deltas = {
        key: float(right["criterion_scores"][key]) - float(left["criterion_scores"][key])
        for key in sorted(left["criterion_scores"])
    }
    semantic_left = left["rubric_semantic_sha256"]
    semantic_right = right["rubric_semantic_sha256"]
    status = "identical" if left["rubric_sha256"] == right["rubric_sha256"] else "version_only"
    compatibility = RubricCompatibility(
        rubric_id=left["rubric_id"],
        left_version=left["rubric_version"],
        right_version=right["rubric_version"],
        left_sha256=left["rubric_sha256"],
        right_sha256=right["rubric_sha256"],
        left_semantic_sha256=semantic_left,
        right_semantic_sha256=semantic_right,
        status=status,
        changes=(),
        comparable=True,
    )
    left_score, right_score = float(left["normalized_total"]), float(right["normalized_total"])
    return ScoreComparison(
        compatibility=compatibility,
        left_score=left_score,
        right_score=right_score,
        delta=right_score - left_score,
        criterion_deltas=criterion_deltas,
    )


__all__ = ["RubricCompatibility", "ScoreComparison", "compare_rubric_versions", "compare_score_reports"]
