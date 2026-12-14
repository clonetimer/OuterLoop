import json

from outerloop.cli import main


def test_audit_manifest_cli_can_verify_its_previous_report(tmp_path, monkeypatch):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "result.json").write_text('{"status":"ok"}', encoding="utf-8")
    first_report = tmp_path / "audit-manifest.json"
    verification_report = tmp_path / "verification.json"

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(first_report)],
    )
    assert main() == 0

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--expected", str(first_report), "--output", str(verification_report)],
    )
    assert main() == 0
    verified = json.loads(verification_report.read_text(encoding="utf-8"))
    assert verified["passed"] is True
    assert len(verified["manifest_sha256"]) == 64


def test_audit_manifest_cli_detects_changes_after_report_creation(tmp_path, monkeypatch):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    result = artifacts / "result.json"
    result.write_text('{"status":"ok"}', encoding="utf-8")
    first_report = tmp_path / "audit-manifest.json"
    verification_report = tmp_path / "verification.json"

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(first_report)],
    )
    assert main() == 0

    result.write_text('{"status":"changed"}', encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--expected", str(first_report), "--output", str(verification_report)],
    )
    assert main() == 3
    assert json.loads(verification_report.read_text(encoding="utf-8"))["passed"] is False


def test_audit_manifest_cli_rejects_tampered_root_digest(tmp_path, monkeypatch):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "result.json").write_text('{"status":"ok"}', encoding="utf-8")
    first_report = tmp_path / "audit-manifest.json"
    verification_report = tmp_path / "verification.json"

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--output", str(first_report)],
    )
    assert main() == 0
    original = json.loads(first_report.read_text(encoding="utf-8"))
    original["manifest_sha256"] = "0" * 64
    first_report.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-manifest", "--artifacts-dir", str(artifacts),
         "--expected", str(first_report), "--output", str(verification_report)],
    )
    assert main() == 3
    assert json.loads(verification_report.read_text(encoding="utf-8"))["passed"] is False
