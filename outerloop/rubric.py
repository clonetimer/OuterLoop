"""Versioned, deterministic rubric definitions and weighted scoring."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class RubricCriterion:
    criterion_id: str
    description: str
    weight: float
    critical: bool = False
    evidence_required: bool = False
    minimum_score: float | None = None


@dataclass(frozen=True)
class Rubric:
    rubric_id: str
    version: str
    criteria: tuple[RubricCriterion, ...]
    score_min: float = 0.0
    score_max: float = 1.0

    def validate(self) -> None:
        if not self.rubric_id.strip() or not self.version.strip():
            raise ValueError("rubric_id and version are required")
        if not self.criteria:
            raise ValueError("rubric must define at least one criterion")
        if not math.isfinite(self.score_min) or not math.isfinite(self.score_max):
            raise ValueError("rubric score bounds must be finite")
        if self.score_max <= self.score_min:
            raise ValueError("rubric score_max must exceed score_min")
        seen: set[str] = set()
        for criterion in self.criteria:
            if not criterion.criterion_id.strip() or not criterion.description.strip():
                raise ValueError("criterion ID and description are required")
            if criterion.criterion_id in seen:
                raise ValueError(f"duplicate rubric criterion: {criterion.criterion_id}")
            if not math.isfinite(criterion.weight) or criterion.weight <= 0:
                raise ValueError(f"criterion weight must be finite and positive: {criterion.criterion_id}")
            if criterion.minimum_score is not None and (
                not math.isfinite(criterion.minimum_score)
                or not self.score_min <= criterion.minimum_score <= self.score_max
            ):
                raise ValueError(f"criterion minimum_score outside rubric bounds: {criterion.criterion_id}")
            if criterion.minimum_score is not None and not criterion.critical:
                raise ValueError(f"minimum_score requires a critical criterion: {criterion.criterion_id}")
            seen.add(criterion.criterion_id)
        total = sum(item.weight for item in self.criteria)
        if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(f"rubric criterion weights must sum to 1.0, got {total:.12g}")

    def canonical_dict(self) -> dict:
        self.validate()
        return {
            "schema_version": 2,
            "rubric_id": self.rubric_id,
            "version": self.version,
            "score_min": self.score_min,
            "score_max": self.score_max,
            "criteria": [
                asdict(item) for item in sorted(self.criteria, key=lambda value: value.criterion_id)
            ],
        }

    @property
    def sha256(self) -> str:
        payload = json.dumps(self.canonical_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def write(self, path: str) -> dict:
        payload = self.canonical_dict()
        payload["sha256"] = self.sha256
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
        return payload

    @classmethod
    def read(cls, path: str) -> Rubric:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        expected = payload.pop("sha256", None)
        schema_version = payload.get("schema_version")
        if schema_version not in {1, 2}:
            raise ValueError("unsupported rubric schema version")
        rubric = cls(
            rubric_id=payload["rubric_id"],
            version=payload["version"],
            score_min=float(payload["score_min"]),
            score_max=float(payload["score_max"]),
            criteria=tuple(RubricCriterion(**item) for item in payload["criteria"]),
        )
        if schema_version == 1:
            legacy = {
                "schema_version": 1,
                "rubric_id": rubric.rubric_id,
                "version": rubric.version,
                "score_min": rubric.score_min,
                "score_max": rubric.score_max,
                "criteria": [
                    {
                        "criterion_id": item.criterion_id,
                        "description": item.description,
                        "weight": item.weight,
                        "critical": item.critical,
                        "evidence_required": item.evidence_required,
                    }
                    for item in sorted(rubric.criteria, key=lambda value: value.criterion_id)
                ],
            }
            legacy_json = json.dumps(legacy, sort_keys=True, separators=(",", ":"))
            actual = hashlib.sha256(legacy_json.encode("utf-8")).hexdigest()
        else:
            actual = rubric.sha256
        if expected != actual:
            raise ValueError("rubric SHA-256 integrity failure")
        return rubric


@dataclass(frozen=True)
class RubricScore:
    total: float
    normalized_total: float
    criterion_scores: dict[str, float]
    rubric_id: str
    rubric_version: str
    rubric_sha256: str
    rubric_semantic_sha256: str
    rubric_semantics: dict
    critical_failures: tuple[str, ...] = ()


def score_rubric(
    rubric: Rubric,
    scores: dict[str, float],
    *,
    evidence_passed: bool | None = None,
) -> RubricScore:
    rubric.validate()
    if any(item.evidence_required for item in rubric.criteria) and evidence_passed is not True:
        raise ValueError("rubric requires a passing claim-level evidence report")
    expected = {item.criterion_id for item in rubric.criteria}
    if set(scores) != expected:
        raise ValueError("criterion score IDs must exactly match the rubric")
    for key, value in scores.items():
        if not math.isfinite(float(value)) or not rubric.score_min <= float(value) <= rubric.score_max:
            raise ValueError(f"criterion score outside rubric bounds: {key}")
    weighted = sum(
        criterion.weight * float(scores[criterion.criterion_id])
        for criterion in rubric.criteria
    )
    normalized = (weighted - rubric.score_min) / (rubric.score_max - rubric.score_min)
    semantic_payload = {
        "rubric_id": rubric.rubric_id,
        "score_min": rubric.score_min,
        "score_max": rubric.score_max,
        "criteria": [
            asdict(item)
            for item in sorted(rubric.criteria, key=lambda value: value.criterion_id)
        ],
    }
    semantic_sha256 = hashlib.sha256(
        json.dumps(semantic_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return RubricScore(
        total=weighted,
        normalized_total=normalized,
        criterion_scores={key: float(value) for key, value in sorted(scores.items())},
        rubric_id=rubric.rubric_id,
        rubric_version=rubric.version,
        rubric_sha256=rubric.sha256,
        rubric_semantic_sha256=semantic_sha256,
        rubric_semantics=semantic_payload,
        critical_failures=tuple(sorted(
            criterion.criterion_id
            for criterion in rubric.criteria
            if criterion.critical
            and criterion.minimum_score is not None
            and float(scores[criterion.criterion_id]) < criterion.minimum_score
        )),
    )


__all__ = ["Rubric", "RubricCriterion", "RubricScore", "score_rubric"]
