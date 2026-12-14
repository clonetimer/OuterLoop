from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .content import AssetKind, ContentAsset, ContentManifest
from .identity import safe_relative


class ContentRegistry:
    """Append-only version store with an explicitly approved active pointer."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        if self.root.is_symlink():
            raise ValueError("registry root cannot be a symlink")
        self.root.mkdir(parents=True, exist_ok=True)
        self.versions = self.root / "versions"
        if self.versions.is_symlink():
            raise ValueError("registry versions directory cannot be a symlink")
        self.versions.mkdir(exist_ok=True)
        self.active_file = self.root / "active.json"
        self.history_file = self.root / "activation-history.jsonl"
        self._validate_control_paths()

    def _validate_control_paths(self) -> None:
        if self.root.is_symlink() or self.versions.is_symlink():
            raise ValueError("registry control directories cannot be symlinks")
        if self.active_file.is_symlink() or self.history_file.is_symlink():
            raise ValueError("registry control files cannot be symlinks")
        if self.active_file.exists() and not self.active_file.is_file():
            raise ValueError("registry active pointer must be a regular file")
        if self.history_file.exists() and not self.history_file.is_file():
            raise ValueError("registry activation history must be a regular file")

    @staticmethod
    def _version(value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
            raise ValueError("invalid content version")
        return value

    @staticmethod
    def _tree_digest_without_manifest(root: Path) -> str:
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
            if path.is_symlink():
                raise ValueError(f"version contains symlink: {path}")
            if not path.is_file() or path.name == "content-manifest.json":
                continue
            rel = path.relative_to(root).as_posix().encode()
            data = path.read_bytes()
            digest.update(len(rel).to_bytes(8, "big"))
            digest.update(rel)
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
        return digest.hexdigest()

    def register(
        self,
        source: str | Path,
        *,
        version: str,
        assets: tuple[ContentAsset, ...],
        parent_version: str | None = None,
    ) -> Path:
        version = self._version(version)
        if parent_version is not None:
            parent_version = self._version(parent_version)
            if parent_version == version:
                raise ValueError("content version cannot be its own parent")
            self._verify_version(parent_version)
        source_path = Path(source)
        target = self.versions / version
        if source_path.is_symlink() or not source_path.is_dir():
            raise ValueError("source must be a real directory")
        if target.exists():
            raise ValueError(f"version is immutable and already exists: {version}")
        for path in source_path.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"source contains symlink: {path}")
            if path.is_file():
                try:
                    path.read_text(encoding="utf-8")
                except UnicodeError as exc:
                    raise ValueError(f"content assets must be UTF-8 text: {path}") from exc

        shutil.copytree(source_path, target)
        try:
            ContentManifest(version, assets, parent_version=parent_version).write(target)
            for path in target.rglob("*"):
                if path.is_file():
                    path.chmod(0o444)
            target.chmod(0o555)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return target


    def register_proposal(self, experience_dir: str | Path) -> Path:
        """Register a validated Inspect proposal package as an immutable candidate version."""
        package = Path(experience_dir)
        if package.is_symlink() or not package.is_dir():
            raise ValueError("proposal experience must be a real directory")
        receipt_path = package / "metadata" / "proposal.json"
        if receipt_path.is_symlink() or not receipt_path.is_file():
            raise ValueError("host-collected proposal receipt is missing")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt.get("status") != "candidate_not_approved":
            raise PermissionError("only unapproved candidate proposal receipts can be registered")
        version = receipt.get("version")
        raw_assets = receipt.get("assets")
        if not isinstance(version, str) or not isinstance(raw_assets, list) or not raw_assets:
            raise ValueError("proposal receipt lacks versioned asset metadata")
        parent_version = receipt.get("parent_version")
        if parent_version is not None and not isinstance(parent_version, str):
            raise TypeError("proposal parent_version must be a string or null")
        assets = []
        for raw in raw_assets:
            if not isinstance(raw, dict):
                raise TypeError("proposal asset metadata must be an object")
            try:
                asset = ContentAsset(
                    asset_id=raw["asset_id"],
                    kind=AssetKind(raw["kind"]),
                    path=raw["path"],
                    version=raw["version"],
                    source=raw["source"],
                    applicability=raw["applicability"],
                    sha256=raw["sha256"],
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("proposal asset metadata is invalid") from exc
            if asset.version != version:
                raise ValueError("proposal asset version differs from proposal version")
            asset.validate()
            assets.append(asset)
        return self.register(
            package,
            version=version,
            assets=tuple(assets),
            parent_version=parent_version,
        )

    def _verify_version(self, version: str, _seen: set[str] | None = None) -> dict:
        version = self._version(version)
        seen = set() if _seen is None else set(_seen)
        if version in seen:
            raise ValueError("content lineage contains a cycle")
        seen.add(version)
        path = self.versions / version
        if path.is_symlink() or not path.is_dir():
            raise ValueError(f"unknown content version: {version}")
        manifest_path = path / "content-manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise ValueError("content manifest missing")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("version") != version:
            raise ValueError("manifest version mismatch")
        for asset in manifest.get("assets", []):
            if asset.get("version") != version:
                raise ValueError(f"asset version mismatch: {asset.get('asset_id')}")
            rel = safe_relative(asset["path"])
            asset_path = path / rel
            if asset_path.is_symlink() or not asset_path.is_file():
                raise ValueError(f"asset missing or unsafe: {rel}")
            actual = hashlib.sha256(asset_path.read_bytes()).hexdigest()
            if actual != asset.get("sha256"):
                raise ValueError(f"asset integrity failure: {rel}")
        actual_tree = self._tree_digest_without_manifest(path)
        if actual_tree != manifest.get("tree_sha256"):
            raise ValueError("content tree integrity failure")
        parent_version = manifest.get("parent_version")
        if parent_version is not None:
            if not isinstance(parent_version, str):
                raise ValueError("content parent_version must be a string or null")
            self._verify_version(parent_version, seen)
        return manifest

    @property
    def active_version(self) -> str | None:
        self._validate_control_paths()
        if not self.active_file.exists():
            return None
        return json.loads(self.active_file.read_text(encoding="utf-8"))["version"]


    def active_content(self) -> dict[str, str]:
        """Read verified active text assets for use as proposal context."""
        version = self.active_version
        if version is None:
            return {}
        manifest = self._verify_version(version)
        root = self.versions / version
        content: dict[str, str] = {}
        for asset in manifest.get("assets", []):
            relative = safe_relative(asset["path"])
            path = root / relative
            try:
                content[relative.as_posix()] = path.read_text(encoding="utf-8")
            except UnicodeError as exc:
                raise ValueError(f"active asset is not UTF-8 text: {relative}") from exc
        return content

    def activate(self, version: str, *, approval: str, gate_passed: bool, action: str = "activate") -> dict:
        self._validate_control_paths()
        version = self._version(version)
        if not gate_passed:
            raise PermissionError("release gate did not pass")
        if not approval.strip():
            raise PermissionError("explicit approval record is required")
        manifest = self._verify_version(version)
        record = {
            "version": version,
            "tree_sha256": manifest["tree_sha256"],
            "approval": approval,
            "action": action,
            "activated_at": datetime.now(timezone.utc).isoformat(),
        }
        fd, temp_name = tempfile.mkstemp(prefix="active-", suffix=".json", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True, indent=2) + "\n")
            os.replace(temp_name, self.active_file)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        history_fd = os.open(self.history_file, flags, 0o600)
        with os.fdopen(history_fd, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def rollback(self, version: str, *, approval: str, gate_passed: bool) -> dict:
        return self.activate(version, approval=approval, gate_passed=gate_passed, action="rollback")
