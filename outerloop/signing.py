"""Detached Ed25519 signatures for retained audit artifacts.

Signatures cover exact artifact bytes. Keep private keys outside the repository
and verify with an independently trusted public key or fingerprint.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import stat
from pathlib import Path


def _crypto():
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
            Ed25519PublicKey,
        )
    except ImportError as exc:
        raise RuntimeError(
            "Install OuterLoop with pip install outerloop[signing]"
        ) from exc
    return serialization, Ed25519PrivateKey, Ed25519PublicKey


def generate_ed25519_keypair(private_path: str | Path, public_path: str | Path) -> dict:
    """Generate PEM Ed25519 keys; never overwrite existing key files."""
    serialization, Ed25519PrivateKey, _ = _crypto()
    private_file, public_file = Path(private_path), Path(public_path)
    if private_file.resolve() == public_file.resolve():
        raise ValueError("private and public key paths must differ")
    if private_file.exists() or public_file.exists():
        raise FileExistsError("refusing to overwrite an existing signing key")
    private_file.parent.mkdir(parents=True, exist_ok=True)
    public_file.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_bytes = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    fd = os.open(private_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(private_bytes)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        fd = os.open(public_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as handle:
            handle.write(public_bytes)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        private_file.unlink(missing_ok=True)
        raise
    return {
        "algorithm": "Ed25519",
        "public_key_sha256": hashlib.sha256(public_bytes).hexdigest(),
        "private_key_path": str(private_file),
        "public_key_path": str(public_file),
    }


def sign_artifact(
    artifact_path: str | Path,
    private_key_path: str | Path,
    signature_path: str | Path,
) -> dict:
    """Create a detached signature over exact artifact bytes."""
    serialization, Ed25519PrivateKey, _ = _crypto()
    artifact, key_file, output = Path(artifact_path), Path(private_key_path), Path(signature_path)
    if artifact.is_symlink() or key_file.is_symlink() or output.exists() or output.is_symlink():
        raise ValueError("artifact/key symlinks and signature overwrite are forbidden")
    if os.name == "posix" and stat.S_IMODE(key_file.stat().st_mode) & 0o077:
        raise PermissionError("private signing key must not be accessible by group or others")
    data = artifact.read_bytes()
    private = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    if not isinstance(private, Ed25519PrivateKey):
        raise TypeError("private key must be Ed25519")
    public_bytes = private.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    envelope = {
        "schema_version": 1,
        "algorithm": "Ed25519",
        "artifact_sha256": hashlib.sha256(data).hexdigest(),
        "public_key_sha256": hashlib.sha256(public_bytes).hexdigest(),
        "signature_base64": base64.b64encode(private.sign(data)).decode("ascii"),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(envelope, handle, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return envelope


def verify_artifact(
    artifact_path: str | Path,
    public_key_path: str | Path,
    signature_path: str | Path,
    *,
    expected_public_key_sha256: str | None = None,
) -> dict:
    """Verify detached signature and optionally pin an independently trusted key."""
    serialization, _, Ed25519PublicKey = _crypto()
    from cryptography.exceptions import InvalidSignature

    artifact, key_file, signature_file = map(
        Path, (artifact_path, public_key_path, signature_path)
    )
    if any(path.is_symlink() for path in (artifact, key_file, signature_file)):
        raise ValueError("artifact, public key, and signature must not be symlinks")
    data = artifact.read_bytes()
    public_bytes = key_file.read_bytes()
    fingerprint = hashlib.sha256(public_bytes).hexdigest()
    findings = []
    try:
        envelope = json.loads(signature_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        envelope = None
        findings.append("invalid_signature_envelope")
    if expected_public_key_sha256 is not None:
        if (
            len(expected_public_key_sha256) != 64
            or any(char not in "0123456789abcdef" for char in expected_public_key_sha256)
        ):
            raise ValueError("expected public-key fingerprint must be lowercase SHA-256 hex")
        if fingerprint != expected_public_key_sha256:
            findings.append("trusted_public_key_fingerprint_mismatch")
    if not isinstance(envelope, dict):
        if "invalid_signature_envelope" not in findings:
            findings.append("invalid_signature_envelope")
        return {
            "schema_version": 1,
            "algorithm": "Ed25519",
            "artifact_sha256": hashlib.sha256(data).hexdigest(),
            "public_key_sha256": fingerprint,
            "verified": False,
            "findings": findings,
        }
    if (
        type(envelope.get("schema_version")) is not int
        or envelope["schema_version"] != 1
        or envelope.get("algorithm") != "Ed25519"
    ):
        findings.append("unsupported_signature_envelope")
    if envelope.get("artifact_sha256") != hashlib.sha256(data).hexdigest():
        findings.append("artifact_digest_mismatch")
    if envelope.get("public_key_sha256") != fingerprint:
        findings.append("public_key_fingerprint_mismatch")
    try:
        public = serialization.load_pem_public_key(public_bytes)
        if not isinstance(public, Ed25519PublicKey):
            raise TypeError("public key must be Ed25519")
        signature = base64.b64decode(envelope["signature_base64"], validate=True)
        public.verify(signature, data)
    except (binascii.Error, InvalidSignature, KeyError, TypeError, ValueError):
        findings.append("signature_verification_failed")
    return {
        "schema_version": 1,
        "algorithm": "Ed25519",
        "artifact_sha256": hashlib.sha256(data).hexdigest(),
        "public_key_sha256": fingerprint,
        "verified": not findings,
        "findings": findings,
    }


__all__ = ["generate_ed25519_keypair", "sign_artifact", "verify_artifact"]
