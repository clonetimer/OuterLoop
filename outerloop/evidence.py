from __future__ import annotations

import json
from pathlib import Path

from .identity import safe_relative, sha256_bytes, tree_digest

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024


class EvidenceSnapshot:
    """Explicit allow-list snapshot. No recursive source discovery is performed."""

    def __init__(self, source: str | Path, destination: str | Path, *, secrets: tuple[str, ...] = ()):
        self.source = Path(source).resolve()
        self.destination = Path(destination)
        if not self.source.is_dir() or self.destination.exists():
            raise ValueError("source must exist and destination must not exist")
        self.destination.mkdir(parents=True)
        self.secrets = tuple(s for s in secrets if s)
        self._files: dict[str, str] = {}
        self._omitted: list[dict[str, str]] = []
        self._total = 0
        self._frozen = False

    def add_file(self, source_path: str | Path, target_path: str, *, required: bool = False) -> bool:
        if self._frozen:
            raise ValueError("snapshot is frozen")
        rel = safe_relative(target_path)
        if rel.as_posix() == "evidence.json" or rel.as_posix() in self._files:
            raise ValueError("reserved or duplicate target path")
        candidate = Path(source_path)
        lexical = candidate if candidate.is_absolute() else Path.cwd() / candidate
        try:
            relative_source = lexical.absolute().relative_to(self.source)
        except ValueError:
            return self._omit(rel, "missing_or_outside_source", required)
        cursor = self.source
        for part in relative_source.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                return self._omit(rel, "symlink", required)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.source) or not resolved.is_file():
            return self._omit(rel, "missing_or_outside_source", required)
        data = resolved.read_bytes()
        if len(data) > MAX_FILE_BYTES or self._total + len(data) > MAX_TOTAL_BYTES:
            return self._omit(rel, "size_limit", required)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return self._omit(rel, "not_utf8_text", required)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        encoded = text.encode("utf-8")
        target = self.destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
        self._files[rel.as_posix()] = sha256_bytes(encoded)
        self._total += len(encoded)
        return True

    def add_text(self, target_path: str, text: str, *, required: bool = False) -> bool:
        if self._frozen:
            raise ValueError("snapshot is frozen")
        rel = safe_relative(target_path)
        if rel.as_posix() == "evidence.json" or rel.as_posix() in self._files:
            raise ValueError("reserved or duplicate target path")
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        data = text.encode("utf-8")
        if len(data) > MAX_FILE_BYTES or self._total + len(data) > MAX_TOTAL_BYTES:
            return self._omit(rel, "size_limit", required)
        target = self.destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self._files[rel.as_posix()] = sha256_bytes(data)
        self._total += len(data)
        return True

    def _omit(self, rel: Path, reason: str, required: bool) -> bool:
        if required:
            raise ValueError(f"required evidence unavailable ({reason}): {rel}")
        self._omitted.append({"path": rel.as_posix(), "reason": reason})
        return False

    def freeze(
        self,
        *,
        source_run_id: str,
        task_revision: str,
        gold_excluded: bool = False,
    ) -> dict:
        if self._frozen:
            raise ValueError("snapshot already frozen")
        if not source_run_id or not task_revision:
            raise ValueError("source_run_id and task_revision are required")
        manifest = {
            "schema_version": 1,
            "source_run_id": source_run_id,
            "task_revision": task_revision,
            "gold_excluded": bool(gold_excluded),
            "files": dict(sorted(self._files.items())),
            "omitted": self._omitted,
            "audit": None,
        }
        (self.destination / "evidence.json").write_text(
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        for path in self.destination.rglob("*"):
            if path.is_file():
                path.chmod(0o444)
        self.destination.chmod(0o555)
        self._frozen = True
        return {**manifest, "tree_sha256": tree_digest(self.destination)}
