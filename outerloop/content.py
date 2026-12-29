from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path

from .identity import safe_relative, tree_digest

_WINDOWS_DEVICE = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.IGNORECASE
)


def _asset_path(name: str) -> Path:
    """Require a canonical path usable by both the Linux renderer and Windows."""
    relative = safe_relative(name)
    if (
        relative.as_posix() != name
        or re.search(r'[<>:"\\|?*\x00-\x1f]', name)
        or any(
            part.endswith((" ", ".")) or _WINDOWS_DEVICE.fullmatch(part.partition(".")[0].rstrip())
            for part in relative.parts
        )
    ):
        raise ValueError(f"nonportable content path: {name!r}")
    return relative


class AssetKind(str, Enum):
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
        relative = _asset_path(self.path)
        try:
            kind = AssetKind(self.kind)
        except ValueError as exc:
            raise ValueError(f"unsupported content asset kind: {self.kind!r}") from exc
        parts = relative.parts
        if kind == AssetKind.INSTRUCTIONS and relative.as_posix() not in {"CLAUDE.md", "AGENTS.md"}:
            raise ValueError("instruction assets must be root CLAUDE.md or AGENTS.md")
        if kind == AssetKind.SKILL and not (
            len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md"
        ):
            raise ValueError("skill assets must use skills/<name>/SKILL.md")
        if kind == AssetKind.KNOWLEDGE and not (
            len(parts) >= 2 and parts[0] == "knowledge" and relative.suffix == ".md"
        ):
            raise ValueError("knowledge assets must be Markdown files under knowledge/")
        if kind == AssetKind.POLICY and not (
            len(parts) >= 2 and parts[0] == "policies" and relative.suffix == ".md"
        ):
            raise ValueError("policy assets must be Markdown files under policies/")
        if kind == AssetKind.EXPERIENCE and not (
            len(parts) >= 2 and parts[0] == "experience" and relative.suffix == ".md"
        ):
            raise ValueError("experience assets must be Markdown files under experience/")
        if not all((self.version, self.source, self.applicability, self.sha256)):
            raise ValueError("asset provenance fields are required")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("sha256 must be lowercase hex")


@dataclass(frozen=True)
class ContentManifest:
    version: str
    assets: tuple[ContentAsset, ...]
    tree_sha256: str = ""
    parent_version: str | None = None

    def write(self, root: str | Path) -> Path:
        base = Path(root)
        if base.is_symlink() or not base.is_dir():
            raise ValueError("content root must be a real directory")
        seen: set[str] = set()
        for asset in self.assets:
            asset.validate()
            if asset.version != self.version:
                raise ValueError(
                    f"asset version mismatch for {asset.asset_id}: {asset.version} != {self.version}"
                )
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
            "parent_version": self.parent_version,
            "tree_sha256": actual_tree,
            "assets": [asdict(a) | {"kind": a.kind.value} for a in self.assets],
        }
        target.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        target.chmod(0o444)
        return target
