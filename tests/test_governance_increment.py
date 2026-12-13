import hashlib

import pytest

from outerloop.audit_bundle import audit_manifest, holm_adjust, verify_audit_manifest
from outerloop.judge_drift import judge_drift
from outerloop.task_outcome import verify_task_outcome


def test_judge_drift_detects_bias():
    gold = {"a": 0.2, "b": 0.4, "c": 0.6}
    current = {k: v + 0.2 for k, v in gold.items()}
    assert judge_drift(gold, gold, gold)["passed"]
    assert not judge_drift(gold, gold, current)["passed"]
    with pytest.raises(ValueError):
        judge_drift(gold, gold, {"a": 0.2})


def test_task_outcome_requires_observed_bytes():
    expected = {"report": hashlib.sha256(b"correct").hexdigest()}
    assert verify_task_outcome(expected, {"report": b"correct"})["passed"]
    assert not verify_task_outcome(expected, {"report": b"wrong"})["passed"]
    assert not verify_task_outcome(expected, {})["passed"]


def test_audit_inventory_detects_changes():
    artifacts = {"report.json": b"{}", "raw.json": b"[]"}
    manifest = audit_manifest(artifacts)
    assert verify_audit_manifest(manifest, artifacts)
    assert not verify_audit_manifest(manifest, {"report.json": b"{}"})
    assert not verify_audit_manifest(manifest, artifacts | {"raw.json": b"[1]"})


def test_holm_adjustment():
    assert holm_adjust({"a": 0.01, "b": 0.03, "c": 0.04}) == pytest.approx(
        {"a": 0.03, "b": 0.06, "c": 0.06}
    )
    with pytest.raises(ValueError):
        holm_adjust({"a": float("nan")})
