import pytest

from outerloop.evidence_review import verify_claim_evidence


def test_evidence_review_rejects_empty_claim_set():
    with pytest.raises(ValueError, match="at least one claim"):
        verify_claim_evidence([], {"docs/source.md": "A sufficiently long source excerpt."})


def test_evidence_review_requires_verbatim_source_bound_citations():
    findings = verify_claim_evidence(
        [{"claim_id": "claim-1", "citations": [
            {"source": "docs/source.md", "quote": "A sufficiently long source excerpt."}
        ]}],
        {"docs/source.md": "A sufficiently long source excerpt."},
    )
    assert len(findings) == 1
    assert findings[0].supported


def test_evidence_review_rejects_quote_not_in_frozen_source():
    findings = verify_claim_evidence(
        [{"claim_id": "claim-1", "citations": [
            {"source": "docs/source.md", "quote": "A fabricated supporting quotation."}
        ]}],
        {"docs/source.md": "A sufficiently long source excerpt."},
    )
    assert not findings[0].supported
