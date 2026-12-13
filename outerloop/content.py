from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

from .identity import safe_relative, tree_digest


class AssetKind(StrEnum):
    INSTRUCTIONS = "instructions"
    SKILL = "skill"
    KNOWLEDGE = "knowledge"
    POLICY = "policy"
    EXPERIENCE = "experience"


@dataclass(frozen=True)
class ContentAsset:
    asset_id: str
    kind: AssetKind
    path: str
    version: str
    source: str
    applicability: str
    sha256: str

    def validate(self) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{1,79}", self.asset_id):
            raise ValueError("invalid asset_id")
        safe_relative(self.path)
        if not all((self.version, self.source, self.applicability, self.sha256)):
            raise ValueError("asset provenance fields are required")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("sha256 must be lowercase hex")


@dataclass(frozen=True)
class ContentManifest:
    version: str
    assets: tuple[ContentAsset, ...]
    tree_sha256: str = ""

    def write(self, root: str | Path) -> Path:
        base = Path(root)
        if base.is_symlink() or not base.is_dir():
            raise ValueError("content root must be a real directory")
        seen: set[str] = set()
        for asset in self.assets:
            asset.validate()
            if asset.asset_id in seen:
                raise ValueError(f"duplicate asset_id: {asset.asset_id}")
            seen.add(asset.asset_id)
            path = base / safe_relative(asset.path)
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"asset file missing or unsafe: {asset.path}")
            if hashlib.sha256(path.read_bytes()).hexdigest() != asset.sha256:
                raise ValueError(f"asset hash mismatch: {asset.path}")
        actual_tree = tree_digest(base)
        if self.tree_sha256 and actual_tree != self.tree_sha256:
            raise ValueError("content tree hash mismatch")
        target = base / "content-manifest.json"
        if target.exists():
            raise ValueError("manifest already exists; manifests are immutable")
        payload = {
            "schema_version": 1,
            "version": self.version,
            "tree_sha256": actual_tree,
            "assets": [asdict(a) | {"kind": a.kind.value} for a in self.assets],
        }
        target.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        target.chmod(0o444)
        return target
