from __future__ import annotations

import hashlib
from pathlib import Path, PureWindowsPath


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree_digest(root: str | Path) -> str:
    """Hash relative paths and file bytes in deterministic order; reject symlinks."""
    base = Path(root)
    if base.is_symlink() or not base.is_dir():
        raise ValueError(f"not a real directory: {base}")
    digest = hashlib.sha256()
    for path in sorted(base.rglob("*"), key=lambda p: p.relative_to(base).as_posix()):
        if path.is_symlink():
            raise ValueError(f"symlink is not allowed: {path}")
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix().encode()
        data = path.read_bytes()
        digest.update(len(rel).to_bytes(8, "big"))
        digest.update(rel)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def safe_relative(value: str) -> Path:
    path = Path(value)
    windows_path = PureWindowsPath(value)
    if (
        path.is_absolute()
        or path.anchor
        or windows_path.is_absolute()
        or bool(windows_path.drive)
        or not path.parts
        or any(p in ("", ".", "..") for p in path.parts)
        or ".." in windows_path.parts
    ):
        raise ValueError(f"unsafe relative path: {value!r}")
    return path
