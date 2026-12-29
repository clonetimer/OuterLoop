import json

from outerloop.cli import main


def test_audit_sign_and_verify_cli_round_trip(tmp_path, monkeypatch):
    private = tmp_path / "signing.pem"
    public = tmp_path / "verify.pem"
    key_report = tmp_path / "key-report.json"
    artifact = tmp_path / "audit.json"
    signature = tmp_path / "audit.sig.json"
    verification = tmp_path / "verification.json"
    artifact.write_text('{"manifest_sha256":"abc","passed":true}', encoding="utf-8")

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-keygen", "--private-key", str(private),
         "--public-key", str(public), "--output", str(key_report)],
    )
    assert main() == 0
    key_info = json.loads(key_report.read_text(encoding="utf-8"))
    assert key_info["algorithm"] == "Ed25519"

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-sign", "--input", str(artifact),
         "--private-key", str(private), "--output", str(signature)],
    )
    assert main() == 0

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-verify", "--input", str(artifact),
         "--public-key", str(public), "--signature", str(signature),
         "--trusted-key-sha256", key_info["public_key_sha256"],
         "--output", str(verification)],
    )
    assert main() == 0
    assert json.loads(verification.read_text(encoding="utf-8"))["verified"] is True


def test_audit_verify_cli_returns_rejection_for_tampered_artifact(tmp_path, monkeypatch):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    artifact, signature = tmp_path / "audit.json", tmp_path / "audit.sig.json"
    verification = tmp_path / "verification.json"
    artifact.write_text('{"gate":"pass"}', encoding="utf-8")
    key_report = tmp_path / "keys.json"

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-keygen", "--private-key", str(private),
         "--public-key", str(public), "--output", str(key_report)],
    )
    assert main() == 0
    key_info = json.loads(key_report.read_text(encoding="utf-8"))
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-sign", "--input", str(artifact),
         "--private-key", str(private), "--output", str(signature)],
    )
    assert main() == 0

    artifact.write_text('{"gate":"changed"}', encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-verify", "--input", str(artifact),
         "--public-key", str(public), "--signature", str(signature),
         "--trusted-key-sha256", key_info["public_key_sha256"],
         "--output", str(verification)],
    )
    assert main() == 3
    assert json.loads(verification.read_text(encoding="utf-8"))["verified"] is False


def test_audit_verify_cli_rejects_untrusted_key_fingerprint(tmp_path, monkeypatch):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    artifact, signature = tmp_path / "audit.json", tmp_path / "audit.sig.json"
    verification, key_report = tmp_path / "verification.json", tmp_path / "keys.json"
    artifact.write_text('{"gate":"pass"}', encoding="utf-8")

    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-keygen", "--private-key", str(private),
         "--public-key", str(public), "--output", str(key_report)],
    )
    assert main() == 0
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-sign", "--input", str(artifact),
         "--private-key", str(private), "--output", str(signature)],
    )
    assert main() == 0
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "audit-verify", "--input", str(artifact),
         "--public-key", str(public), "--signature", str(signature),
         "--trusted-key-sha256", "0" * 64, "--output", str(verification)],
    )
    assert main() == 3
    report = json.loads(verification.read_text(encoding="utf-8"))
    assert report["verified"] is False
    assert "trusted_public_key_fingerprint_mismatch" in report["findings"]
