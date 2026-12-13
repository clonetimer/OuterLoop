"""Identity primitives shared by evidence snapshots and experience packages.

This layer is deliberately domain-agnostic. It knows nothing about tasks,
metrics, campaigns, or audit status: it only computes content identity and
validates the *shape* of an experience package.

Dependency direction (one-hand rule): ``evolution`` may import ``infra``;
``infra`` must never import ``evolution`` or any campaign.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md")


def tree_digest(root: str | Path) -> str:
    """Stable SHA-256 over the relative paths and bytes under ``root``.

    Path ordering is normalized and directory entries are ignored, so the
    digest depends on file content and relative names only -- not on mtime,
    inode, or filesystem traversal order. The snapshot manifest
    (``evidence.json``) is included when present, which is what makes a
    frozen snapshot tamper-evident.
    """
    base = Path(root)
    if not base.is_dir() or base.is_symlink():
        raise ValueError(f"tree_digest requires a real directory: {base}")
    h = hashlib.sha256()
    for path in sorted(base.rglob("*"), key=lambda p: p.relative_to(base).as_posix()):
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix()
        data = path.read_bytes()
        h.update(len(rel.encode("utf-8")).to_bytes(8, "big"))
        h.update(rel.encode("utf-8"))
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return h.hexdigest()


def write_identity(path: str | Path, record: dict) -> None:
    """Atomically write a canonical JSON identity record.

    Canonical form matters: the file's own bytes are part of the tree digest.
    Sorting keys and appending a newline makes the digest stable across
    Python versions and dict insertion orders.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)


class ExperienceSpec:
    """Package contract: one root instruction file, optional skills, no binaries.

    ``verify()`` is the *only* place that decides whether a directory is a
    loadable experience package. It checks structure, rejects symlinks and
    non-text files, and re-checks the content hash. A caller can freeze a
    package with a digest computed before copying; if the copy drifts, the
    re-verification below fails closed.
    """

    MAX_FILES = 200
    MAX_BYTES = 32 * 1024 * 1024

    def __init__(self, path: str | Path, tree_sha256: str):
        self.path = Path(path)
        self.tree_sha256 = tree_sha256

    def verify(self) -> dict:
        """Return a summary on success; raise ValueError on any violation."""
        root = self.path
        if root.is_symlink() or not root.is_dir():
            raise ValueError(f"Experience package is not a real directory: {root}")

        files = [p for p in root.rglob("*") if p.is_file()]
        if not files:
            raise ValueError("Experience package is empty")
        if len(files) > self.MAX_FILES:
            raise ValueError(f"Experience package has {len(files)} files, limit {self.MAX_FILES}")
        total = sum(p.stat().st_size for p in files)
        if total > self.MAX_BYTES:
            raise ValueError(f"Experience package is {total} bytes, limit {self.MAX_BYTES}")

        for path in root.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"Experience package contains a symlink: {path}")
            if path.is_file():
                try:
                    path.read_text(encoding="utf-8")
                except (UnicodeError, OSError) as exc:
                    raise ValueError(f"Experience package contains a non-text file: {path}") from exc

        rels = {p.relative_to(root).as_posix() for p in files}
        roots = sorted(r for r in rels if "/" not in r)
        instruction_roots = [r for r in roots if r in INSTRUCTION_FILES]
        if len(instruction_roots) != 1:
            raise ValueError(
                f"Experience package needs exactly one root instruction file "
                f"({'/'.join(INSTRUCTION_FILES)}), found {instruction_roots}"
            )
        other_roots = [r for r in roots if r not in INSTRUCTION_FILES]
        if other_roots:
            raise ValueError(f"Experience package has unexpected root files: {other_roots}")

        for rel in rels:
            parts = rel.split("/")
            if parts[0] == "skills" and len(parts) < 3:
                raise ValueError(f"Malformed skill entry (needs skills/<name>/SKILL.md): {rel}")

        actual = tree_digest(root)
        if actual != self.tree_sha256:
            raise ValueError(
                f"Experience package seal mismatch: expected {self.tree_sha256}, got {actual}"
            )
        return {"files": len(files), "bytes": total, "tree_sha256": actual}


__all__ = ["ExperienceSpec", "INSTRUCTION_FILES", "tree_digest", "write_identity"]
