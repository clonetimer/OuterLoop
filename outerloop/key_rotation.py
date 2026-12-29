"""Offline Ed25519 handovers anchored by independent trust and generation inputs."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from .comparison import read_json
from .identity import sha256_bytes
from .signing import _crypto, sign_artifact, verify_artifact

_PUBLIC = "previous.pub.pem"
_BODY = "rotation.json"
_SIGNATURE = "rotation.sig.json"


def _public_bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("public key must be a regular file")
    raw = path.read_bytes()
    serialization, _, ed25519 = _crypto()
    from cryptography.exceptions import UnsupportedAlgorithm

    try:
        key = serialization.load_pem_public_key(raw)
    except UnsupportedAlgorithm as exc:
        raise ValueError("unsupported public key") from exc
    if not isinstance(key, ed25519):
        raise TypeError("expected an Ed25519 public key")
    if raw != key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ):
        raise ValueError("expected a single canonical public PEM as written by audit-keygen")
    return raw


def _statement(generation: int, old: str, new: str, parent: str | None) -> bytes:
    record = {
        "schema_version": 1,
        "kind": "outerloop-audit-key-rotation",
        "generation": generation,
        "previous_public_key_sha256": old,
        "next_public_key_sha256": new,
        "previous_record_sha256": parent,
    }
    return (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("ascii")


def _history(
    chain: Sequence[Path],
    public_key: Path,
    root_pin: str,
    expected_generation: int,
    expected_rotation_sha256: str | None = None,
) -> tuple[list[str], str | None]:
    """Return the authorized key pins and last statement digest. No trust state is modified."""
    if type(expected_generation) is not int or expected_generation != len(chain):
        raise ValueError("expected generation must equal the full rotation count")
    if not isinstance(root_pin, str) or not re.fullmatch("[0-9a-f]{64}", root_pin):
        raise ValueError("invalid independently trusted root fingerprint")
    for directory in chain:
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("expected a rotation directory")
        entries = list(directory.iterdir())
        if {p.name for p in entries} != {_PUBLIC, _BODY, _SIGNATURE} or any(
            p.is_symlink() or not p.is_file() for p in entries
        ):
            raise ValueError("unexpected rotation file set")
    pins = [sha256_bytes(_public_bytes(path / _PUBLIC)) for path in chain]
    pins.append(sha256_bytes(_public_bytes(public_key)))
    if pins[0] != root_pin:
        raise ValueError("untrusted starting key")
    if len(set(pins)) != len(pins):
        raise ValueError("rotation cannot reuse a key")
    parent = None
    for index, path in enumerate(chain):
        # Rebuild the entire authorized statement from the ordered public keys.
        # Never select the next key or the generation from unverified input.
        statement = _statement(index + 1, pins[index], pins[index + 1], parent)
        signature = path / _SIGNATURE
        envelope = read_json(signature.read_bytes())
        if set(envelope) != {
            "algorithm",
            "schema_version",
            "artifact_sha256",
            "public_key_sha256",
            "signature_base64",
        }:
            raise ValueError("unexpected rotation signature fields")
        result = verify_artifact(
            path / _BODY,
            path / _PUBLIC,
            signature,
            expected_public_key_sha256=pins[index],
        )
        parent = sha256_bytes(statement)
        if not result["verified"] or result["artifact_sha256"] != parent:
            raise ValueError(f"rotation {index + 1} does not authorize this history")
    if expected_rotation_sha256 is not None and expected_rotation_sha256 != parent:
        raise ValueError("rotation record differs from the trusted checkpoint")
    return pins, parent


def rotate_key(
    chain: Sequence[Path],
    public_key: Path,
    root_pin: str,
    expected_generation: int,
    *,
    private_key: Path,
    next_public_key: Path,
    output: Path,
    expected_rotation_sha256: str | None = None,
) -> dict:
    """Authorize one new public key. The caller retains both the original and new secrets."""
    if output.is_symlink() or output.exists():
        raise FileExistsError("refusing to overwrite a rotation")
    if any(output.resolve().is_relative_to(path.resolve()) for path in chain):
        raise ValueError("a rotation must be outside all prior records")
    pins, parent = _history(
        chain, public_key, root_pin, expected_generation, expected_rotation_sha256
    )
    new = sha256_bytes(_public_bytes(next_public_key))
    if new in pins:
        raise ValueError("rotation cannot reuse a key")
    if private_key.is_symlink() or not private_key.is_file():
        raise ValueError("private key must be a regular file")
    statement = _statement(expected_generation + 1, pins[-1], new, parent)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "handover"
        stage.mkdir()
        (stage / _PUBLIC).write_bytes(_public_bytes(public_key))
        (stage / _BODY).write_bytes(statement)
        sign_artifact(stage / _BODY, private_key, stage / _SIGNATURE)
        _history(
            [*chain, stage],
            next_public_key,
            root_pin,
            expected_generation + 1,
            sha256_bytes(statement),
        )
        stage.rename(output)
    return {
        "generation": expected_generation + 1,
        "public_key_sha256": new,
        "rotation_sha256": sha256_bytes(statement),
    }


def resolve_release_pin(args: argparse.Namespace) -> str:
    """Keep direct verification available only when all rotation options are absent."""
    if args.rotation_chain is None:
        if args.expected_generation is not None or args.expected_rotation_sha256 is not None:
            raise ValueError("rotation checkpoint requires --rotation-chain")
        return args.trusted_key_sha256
    pins, _ = _history(
        args.rotation_chain,
        args.public_key,
        args.trusted_key_sha256,
        args.expected_generation,
        args.expected_rotation_sha256,
    )
    return pins[-1]


def add_chain_options(parser, *, required_generation: bool = False) -> None:
    parser.add_argument(
        "--rotation-chain", nargs="+", type=Path, help="rotation folders, oldest first"
    )
    parser.add_argument(
        "--expected-generation",
        type=int,
        required=required_generation,
        help="independently expected current generation, starting at zero",
    )
    parser.add_argument(
        "--expected-rotation-sha256", help="independently pinned last record digest"
    )


def add_rotation_parsers(commands) -> None:
    rotate = commands.add_parser("audit-rotate", help="authorize the next audit public key")
    rotate.add_argument("--private-key", type=Path, required=True)
    rotate.add_argument("--next-public-key", type=Path, required=True)
    rotate.add_argument("--output", type=Path, required=True)
    check = commands.add_parser("audit-chain", help="verify the current audit public key")
    for parser in (rotate, check):
        parser.add_argument("--public-key", type=Path, required=True, help="current public PEM")
        parser.add_argument(
            "--trusted-key-sha256", required=True, help="trusted root PEM fingerprint"
        )
        add_chain_options(parser, required_generation=True)


def run_rotation(args: argparse.Namespace) -> int:
    params = (
        args.rotation_chain or [],
        args.public_key,
        args.trusted_key_sha256,
        args.expected_generation,
    )
    try:
        if args.command == "audit-rotate":
            result = rotate_key(
                *params,
                private_key=args.private_key,
                next_public_key=args.next_public_key,
                output=args.output,
                expected_rotation_sha256=args.expected_rotation_sha256,
            )
        else:
            pins, tip = _history(*params, args.expected_rotation_sha256)
            result = {
                "generation": args.expected_generation,
                "public_key_sha256": pins[-1],
                "rotation_sha256": tip,
            }
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        print(f"{args.command} rejected: {exc}", file=sys.stderr)
        return 3
