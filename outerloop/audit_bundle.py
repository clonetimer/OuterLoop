"""Content-addressed audit inventory and Holm multiple-testing correction."""

import hashlib
import json
import math
from pathlib import PurePosixPath


def audit_manifest(artifacts: dict[str, bytes]) -> dict[str, str]:
    if not artifacts:
        raise ValueError("empty audit bundle")
    result = {}
    for name, data in sorted(artifacts.items()):
        if (
            not isinstance(name, str)
            or not name
            or "\\" in name
            or PurePosixPath(name).is_absolute()
            or any(part in {"", ".", ".."} for part in name.split("/"))
        ):
            raise ValueError("audit artifact names must be canonical relative paths")
        if not isinstance(data, bytes):
            raise TypeError(f"audit artifact content must be bytes: {name}")
        result[name] = hashlib.sha256(data).hexdigest()
    return result


def audit_manifest_digest(manifest: dict[str, str]) -> str:
    """Return a canonical root digest for the path-to-file-hash inventory."""
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("non-empty audit manifest required")
    for path, digest in manifest.items():
        if (
            not isinstance(path, str)
            or not path
            or "\\" in path
            or PurePosixPath(path).is_absolute()
            or any(part in {"", ".", ".."} for part in path.split("/"))
        ):
            raise ValueError("audit manifest paths must be canonical relative paths")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            raise ValueError("audit manifest entries must be SHA-256 hex digests")
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_audit_manifest(expected: dict[str, str], artifacts: dict[str, bytes]) -> bool:
    return bool(expected) and audit_manifest(artifacts) == expected if artifacts else False


def holm_adjust(p_values: dict[str, float]) -> dict[str, float]:
    """Holm step-down adjusted p-values for a predeclared hypothesis family."""
    if not p_values or any(not math.isfinite(p) or not 0 <= p <= 1 for p in p_values.values()):
        raise ValueError("nonempty valid p-values required")
    ordered = sorted(p_values.items(), key=lambda item: (item[1], item[0]))
    result = {}
    previous = 0.0
    for index, (name, value) in enumerate(ordered):
        previous = min(1.0, max(previous, (len(ordered) - index) * value))
        result[name] = previous
    return result
