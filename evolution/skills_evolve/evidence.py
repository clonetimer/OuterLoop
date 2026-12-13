"""Bounded, redacted, read-only snapshots of evidence explicitly selected by a caller.

Ported from the one-hand implementation. The caller -- never this module --
decides which files are eligible evidence. There is no directory scan and no
implicit default: a file that is not explicitly copied or added does not
exist for evolution.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from infra.agent_runtime import tree_digest, write_identity

MAX_FILE = 2 * 1024**2
MAX_EVIDENCE = 32 * 1024**2


def within_root(path: str | Path, root: str | Path) -> bool:
    """Whether ``path`` resolves inside ``root`` without crossing a symlink."""
    path, root = Path(path), Path(root)
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    return (
        ".." not in relative.parts
        and path.resolve().is_relative_to(root.resolve())
        and not any((root / part).is_symlink() for part in (relative, *relative.parents))
    )


class EvidenceSnapshot:
    """Collect explicitly selected text into a frozen, hashed evidence dir."""

    def __init__(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        secrets=(),
        max_file: int = MAX_FILE,
        max_total: int = MAX_EVIDENCE,
    ):
        self.source, self.destination = Path(source), Path(destination)
        self.secrets, self.max_file, self.max_total = tuple(secrets), max_file, max_total
        self.files: dict[str, str] = {}
        self.omitted: list[str] = []
        self.total = 0
        self.frozen = False
        if not self.source.is_dir():
            raise ValueError(f"Evidence source must be a directory: {self.source}")
        self.destination.mkdir(parents=True, exist_ok=False)

    def _relative(self, relative: str | Path) -> Path:
        if self.frozen:
            raise ValueError("Evidence snapshot is already frozen")
        relative = Path(relative)
        if (
            relative.is_absolute()
            or bool(relative.anchor)  # Windows: Path('/abs').is_absolute() is False
            or ".." in relative.parts
            or relative == Path(".")
            or relative.parts[0] == "evidence.json"
        ):
            raise ValueError(f"Unsafe or reserved evidence output path: {relative}")
        if str(relative) in self.files:
            raise ValueError(f"Duplicate evidence output path: {relative}")
        return relative

    def omit(self, relative: str | Path) -> None:
        """Record an intentionally excluded file; absence must stay auditable."""
        self.omitted.append(str(self._relative(relative)))

    def _reject(self, relative: str | Path, required: bool, reason: str) -> None:
        if required:
            raise ValueError(f"Required evolution evidence {reason}: {relative}")
        self.omit(relative)

    def copy(self, source: str | Path, relative: str | Path, *, required: bool = False) -> str | None:
        """Copy one selected text file, returning its redacted text.

        Returning the text lets the campaign validate source content itself
        (the shared method never interprets scoring protocols).
        """
        source, relative = Path(source), self._relative(relative)
        if not within_root(source, self.source) or not source.is_file():
            self._reject(relative, required, "is missing or unsafe")
            return None
        if source.is_symlink():
            self._reject(relative, required, "is a symlink")
            return None
        limit = self.max_total if required else self.max_file
        if source.stat().st_size > limit or self.total + source.stat().st_size > self.max_total:
            self._reject(relative, required, "exceeds the evidence limit")
            return None
        try:
            text = source.read_text(encoding="utf-8")
        except UnicodeError:
            self._reject(relative, required, "is not text")
            return None
        return text if self.add_text(relative, text, required=required) else None

    def add_text(self, relative: str | Path, text: str, *, required: bool = False) -> bool:
        """Add campaign-prepared text, applying the same redaction and limits."""
        relative = self._relative(relative)
        for secret in self.secrets:
            if secret:
                text = text.replace(secret, "[REDACTED]")
        size = len(text.encode("utf-8"))
        if (
            size > (self.max_total if required else self.max_file)
            or self.total + size > self.max_total
        ):
            self._reject(relative, required, "exceeds the evidence limit")
            return False
        target = self.destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        self.files[str(relative)] = hashlib.sha256(target.read_bytes()).hexdigest()
        self.total += size
        return True

    def freeze(self, **metadata) -> dict:
        """Write the manifest, then make the whole snapshot read-only."""
        if self.frozen:
            raise ValueError("Evidence snapshot is already frozen")
        if {"files", "omitted", "tree_sha256"} & metadata.keys():
            raise ValueError("Evidence metadata cannot override file identity")
        record = {"files": self.files, "omitted": self.omitted, **metadata}
        write_identity(self.destination / "evidence.json", record)
        for path in sorted(self.destination.rglob("*"), key=lambda p: p.as_posix()):
            path.chmod(0o555 if path.is_dir() else 0o444)
        self.destination.chmod(0o555)
        self.frozen = True
        return {"tree_sha256": tree_digest(self.destination), **record}


__all__ = ["EvidenceSnapshot", "MAX_EVIDENCE", "MAX_FILE", "within_root"]
