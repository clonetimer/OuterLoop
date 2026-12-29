"""Exact-quote evidence verification for claim-level evaluation outputs."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class EvidenceFinding:
    claim_id: str
    supported: bool
    citations_checked: int
    valid_citations: int
    reasons: tuple[str, ...]


def verify_claim_evidence(
    claims: list[dict],
    evidence: dict[str, str],
    *,
    require_citation: bool = True,
) -> list[EvidenceFinding]:
    """Verify citations by exact quote matching against a frozen evidence mapping.

    Citation shape: {"source": "relative/path", "quote": "verbatim text"}.
    This is a deterministic provenance check, not semantic entailment or truth proof.
    """
    if not isinstance(claims, list) or not claims:
        raise ValueError("at least one claim is required; empty claim sets cannot pass")
    if not isinstance(evidence, dict) or not evidence:
        raise ValueError("a non-empty frozen evidence mapping is required")
    for source, text in evidence.items():
        if (
            not isinstance(source, str)
            or source.startswith("/")
            or "\\" in source
            or any(part in {"", ".", ".."} for part in source.split("/"))
        ):
            raise ValueError(f"unsafe evidence source path: {source!r}")
        if not isinstance(text, str):
            raise TypeError(f"evidence content must be text: {source}")

    findings = []
    seen: set[str] = set()
    for claim in claims:
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip() or claim_id in seen:
            raise ValueError("claim IDs must be non-empty and unique")
        seen.add(claim_id)
        citations = claim.get("citations", [])
        if not isinstance(citations, list):
            raise TypeError(f"citations must be a list: {claim_id}")
        reasons = []
        valid = 0
        for citation in citations:
            if not isinstance(citation, dict):
                reasons.append("citation_not_object")
                continue
            source, quote = citation.get("source"), citation.get("quote")
            if source not in evidence:
                reasons.append("source_not_in_frozen_evidence")
                continue
            if not isinstance(quote, str) or len(quote.strip()) < 8:
                reasons.append("quote_missing_or_too_short")
                continue
            if quote not in evidence[source]:
                reasons.append("quote_not_found_verbatim")
                continue
            valid += 1
        if require_citation and not citations:
            reasons.append("citation_required")
        if citations and valid == 0:
            reasons.append("no_valid_citation")
        findings.append(EvidenceFinding(
            claim_id=claim_id,
            supported=(
                bool(citations) and valid == len(citations) and not reasons
                if require_citation
                else (not citations or (valid == len(citations) and not reasons))
            ),
            citations_checked=len(citations),
            valid_citations=valid,
            reasons=tuple(reasons),
        ))
    return findings


def evidence_manifest(evidence: dict[str, str]) -> dict:
    """Return stable source hashes for inclusion in an audit report."""
    return {
        path: hashlib.sha256(content.encode("utf-8")).hexdigest()
        for path, content in sorted(evidence.items())
    }


__all__ = ["EvidenceFinding", "evidence_manifest", "verify_claim_evidence"]
