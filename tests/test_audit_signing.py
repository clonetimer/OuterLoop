import hashlib
import json
import os
import stat

import pytest

from outerloop.signing import (
    generate_ed25519_keypair,
    sign_artifact,
    verify_artifact,
)


def test_ed25519_audit_signature_round_trip_and_tamper_detection(tmp_path):
    private = tmp_path / "keys" / "signing.pem"
    public = tmp_path / "keys" / "verify.pem"
    artifact = tmp_path / "release-gate.json"
    signature = tmp_path / "release-gate.sig.json"
    artifact.write_text('{"gate":"passed","campaign":"offline-001"}', encoding="utf-8")

    generated = generate_ed25519_keypair(private, public)
    assert generated["algorithm"] == "Ed25519"
    if os.name == "posix":
        assert stat.S_IMODE(private.stat().st_mode) == 0o600

    envelope = sign_artifact(artifact, private, signature)
    assert envelope["artifact_sha256"]
    verified = verify_artifact(
        artifact, public, signature,
        expected_public_key_sha256=generated["public_key_sha256"],
    )
    assert verified["verified"] is True
    assert verified["findings"] == []

    artifact.write_text('{"gate":"passed","campaign":"tampered"}', encoding="utf-8")
    tampered = verify_artifact(artifact, public, signature)
    assert tampered["verified"] is False
    assert "artifact_digest_mismatch" in tampered["findings"]
    assert "signature_verification_failed" in tampered["findings"]


def test_ed25519_signature_rejects_wrong_public_key(tmp_path):
    private_a, public_a = tmp_path / "a.pem", tmp_path / "a.pub"
    private_b, public_b = tmp_path / "b.pem", tmp_path / "b.pub"
    artifact, signature = tmp_path / "artifact.json", tmp_path / "artifact.sig.json"
    artifact.write_text('{"evidence":"frozen"}', encoding="utf-8")
    generate_ed25519_keypair(private_a, public_a)
    generate_ed25519_keypair(private_b, public_b)
    sign_artifact(artifact, private_a, signature)

    result = verify_artifact(artifact, public_b, signature)
    assert result["verified"] is False
    assert "public_key_fingerprint_mismatch" in result["findings"]

    trusted = verify_artifact(
        artifact,
        public_b,
        signature,
        expected_public_key_sha256=hashlib.sha256(public_a.read_bytes()).hexdigest(),
    )
    assert "trusted_public_key_fingerprint_mismatch" in trusted["findings"]


def test_ed25519_key_generation_never_overwrites_existing_keys(tmp_path):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    private.write_text("existing private key placeholder", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        generate_ed25519_keypair(private, public)
    assert private.read_text(encoding="utf-8") == "existing private key placeholder"
    assert not public.exists()


def test_ed25519_signing_rejects_permissive_private_key_mode(tmp_path):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    artifact, signature = tmp_path / "artifact.json", tmp_path / "artifact.sig.json"
    artifact.write_text("audit evidence", encoding="utf-8")
    generate_ed25519_keypair(private, public)
    if os.name == "posix":
        private.chmod(0o644)
        with pytest.raises(PermissionError, match="group or others"):
            sign_artifact(artifact, private, signature)
    else:
        pytest.skip("POSIX private-key mode check is not applicable")


def test_ed25519_signature_file_is_not_overwritten(tmp_path):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    artifact, signature = tmp_path / "artifact.json", tmp_path / "artifact.sig.json"
    artifact.write_text("audit evidence", encoding="utf-8")
    generate_ed25519_keypair(private, public)
    sign_artifact(artifact, private, signature)
    with pytest.raises(ValueError, match="overwrite"):
        sign_artifact(artifact, private, signature)


def test_ed25519_verifier_rejects_malformed_signature_envelope(tmp_path):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    artifact, signature = tmp_path / "artifact.json", tmp_path / "artifact.sig.json"
    artifact.write_text("audit evidence", encoding="utf-8")
    generate_ed25519_keypair(private, public)
    sign_artifact(artifact, private, signature)

    envelope = json.loads(signature.read_text(encoding="utf-8"))
    envelope["signature_base64"] = "%%%not-base64%%%"
    signature.write_text(json.dumps(envelope), encoding="utf-8")
    result = verify_artifact(artifact, public, signature)
    assert result["verified"] is False
    assert "signature_verification_failed" in result["findings"]


def test_ed25519_verifier_rejects_invalid_json_signature_envelope(tmp_path):
    private, public = tmp_path / "signing.pem", tmp_path / "verify.pem"
    artifact, signature = tmp_path / "artifact.json", tmp_path / "artifact.sig.json"
    artifact.write_text("audit evidence", encoding="utf-8")
    generate_ed25519_keypair(private, public)
    signature.write_text("{broken", encoding="utf-8")
    result = verify_artifact(artifact, public, signature)
    assert result["verified"] is False
    assert "invalid_signature_envelope" in result["findings"]
