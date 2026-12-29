"""Build and replay gate reports from the very same immutable input bytes."""

from __future__ import annotations

import json
from dataclasses import asdict

from .audit_bundle import holm_adjust
from .gates import GatePolicy, evaluate_gate
from .identity import sha256_bytes
from .paired import compare_rows, compare_slices, paired_permutation_p_value


def _unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON field: {name}")
        result[name] = value
    return result


def _nonfinite(value):
    raise ValueError(f"non-finite JSON number: {value}")


def read_json(raw: bytes, expected: type = dict):
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_nonfinite)
    if not isinstance(value, expected):
        raise TypeError(f"expected JSON {expected.__name__}")
    return value


def comparison_report(
    r0: bytes,
    r1: bytes,
    *,
    policy: GatePolicy,
    campaign_id: str | None,
    slice_field: str | None,
    safety_passed: bool,
    approval_record: str | None,
    session: bytes | None = None,
    audit: bytes | None = None,
) -> dict:
    """No file paths in the supplied evidence are followed."""
    left, right = read_json(r0, list), read_json(r1, list)
    paired = compare_rows(right, left)
    slices = compare_slices(right, left, slice_field=slice_field) if slice_field else None
    adjusted = None
    if slices and all(value.n_pairs >= 2 for value in slices.values()):
        adjusted = holm_adjust(
            {label: paired_permutation_p_value(value) for label, value in slices.items()}
        )
    session_ok = None if session is None else read_json(session).get("session_compliant") is True
    audit_ok = None if audit is None else read_json(audit).get("passed") is True
    gate = evaluate_gate(
        paired,
        policy,
        safety_passed=safety_passed,
        human_approved=bool(approval_record),
        slice_reports=slices,
        agent_session_passed=session_ok,
        audit_manifest_passed=audit_ok,
    )
    return {
        "schema_version": 1,
        "r0_sha256": sha256_bytes(r0),
        "r1_sha256": sha256_bytes(r1),
        "campaign_id": campaign_id,
        "policy": asdict(policy),
        "slice_field": slice_field,
        "paired_report": asdict(paired) | ({"campaign_id": campaign_id} if campaign_id else {}),
        "slice_reports": {label: asdict(v) for label, v in slices.items()} if slices else None,
        "slice_p_values_holm_adjusted": adjusted,
        "gate": asdict(gate),
        "safety_evidence_supplied": safety_passed,
        "approval_record": approval_record,
        "agent_session_sha256": sha256_bytes(session) if session is not None else None,
        "agent_session_compliant": session_ok,
        "audit_manifest_report_sha256": sha256_bytes(audit) if audit is not None else None,
        "audit_manifest_verified": audit_ok,
    }
