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


def load_evidence_snapshot(
    root: str | Path,
    *,
    require_gold_excluded: bool = False,
) -> tuple[dict, dict[str, str], str]:
    """Verify a frozen evidence manifest and return its allow-listed UTF-8 files."""
    base = Path(root)
    if base.is_symlink() or not base.is_dir():
        raise ValueError("evidence must be a real frozen directory")
    manifest_path = base / "evidence.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("frozen evidence manifest is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not manifest.get("source_run_id") or not manifest.get("task_revision"):
        raise ValueError("evidence provenance is incomplete")
    if require_gold_excluded and manifest.get("gold_excluded") is not True:
        raise PermissionError("evidence must attest gold_excluded=true")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("evidence manifest contains no allow-listed files")

    evidence: dict[str, str] = {}
    expected_paths = {"evidence.json"}
    total = 0
    for raw_path, expected_hash in sorted(files.items()):
        relative = safe_relative(raw_path)
        if any(
            part.lower() in {"gold", "golden", "answer_key", "answer-key", "ground_truth", "ground-truth"}
            for part in relative.parts
        ):
            raise PermissionError(f"gold-like evidence path is forbidden: {relative}")
        cursor = base
        for part in relative.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ValueError(f"evidence path contains a symlink: {relative}")
        source = base / relative
        if not source.is_file() or not isinstance(expected_hash, str):
            raise ValueError(f"evidence file missing or invalid: {relative}")
        data = source.read_bytes()
        total += len(data)
        if len(data) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise ValueError("evidence exceeds configured size limits")
        if sha256_bytes(data) != expected_hash:
            raise ValueError(f"evidence hash mismatch: {relative}")
        try:
            evidence[relative.as_posix()] = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"evidence must be UTF-8 text: {relative}") from exc
        expected_paths.add(relative.as_posix())

    actual_paths = set()
    for path in base.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"evidence snapshot contains a symlink: {path}")
        if path.is_file():
            actual_paths.add(path.relative_to(base).as_posix())
    if actual_paths != expected_paths:
        raise ValueError("evidence directory contains unlisted or missing files")
    return manifest, evidence, tree_digest(base)
