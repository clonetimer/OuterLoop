from __future__ import annotations

import shutil
from pathlib import Path

from .identity import tree_digest

INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md")
MAX_FILES = 200
MAX_BYTES = 32 * 1024 * 1024


class ExperienceSpec:
    """Validate the structure, size, text encoding, and seal of a frozen experience."""

    def __init__(self, path: str | Path, tree_sha256: str):
        self.path = Path(path)
        self.tree_sha256 = tree_sha256

    def verify(self) -> dict:
        root = self.path
        if root.is_symlink() or not root.is_dir():
            raise ValueError(f"Experience package is not a real directory: {root}")
        files = [path for path in root.rglob("*") if path.is_file()]
        if not files:
            raise ValueError("Experience package is empty")
        if len(files) > MAX_FILES:
            raise ValueError(f"Experience package has {len(files)} files, limit {MAX_FILES}")
        total = sum(path.stat().st_size for path in files)
        if total > MAX_BYTES:
            raise ValueError(f"Experience package is {total} bytes, limit {MAX_BYTES}")

        for path in root.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"Experience package contains a symlink: {path}")
            if path.is_file():
                try:
                    path.read_text(encoding="utf-8")
                except (UnicodeError, OSError) as exc:
                    raise ValueError(f"Experience package contains non-text file: {path}") from exc

        relative_paths = {path.relative_to(root).as_posix() for path in files}
        root_files = sorted(path for path in relative_paths if "/" not in path)
        instructions = [path for path in root_files if path in INSTRUCTION_FILES]
        if len(instructions) != 1:
            raise ValueError(
                "Experience package needs exactly one root instruction file "
                f"({', '.join(INSTRUCTION_FILES)}); found {instructions}"
            )
        unexpected = [path for path in root_files if path not in INSTRUCTION_FILES]
        if unexpected:
            raise ValueError(f"Experience package has unexpected root files: {unexpected}")

        skill_names = {
            parts[1]
            for rel in relative_paths
            if (parts := rel.split("/"))[0] == "skills" and len(parts) >= 3
        }
        malformed = [
            rel for rel in relative_paths
            if rel.startswith("skills/") and len(rel.split("/")) < 3
        ]
        if malformed:
            raise ValueError(f"Malformed skill entry; expected skills/<name>/SKILL.md: {malformed}")
        for name in skill_names:
            if f"skills/{name}/SKILL.md" not in relative_paths:
                raise ValueError(f"Skill {name!r} is missing skills/{name}/SKILL.md")

        actual = tree_digest(root)
        if actual != self.tree_sha256:
            raise ValueError(f"Experience package seal mismatch: expected {self.tree_sha256}, got {actual}")
        return {"files": len(files), "bytes": total, "tree_sha256": actual}


def freeze_experience(source: str | Path, destination: str | Path) -> dict:
    """Validate, copy, re-verify, and make an experience package read-only."""
    source_path, destination_path = Path(source), Path(destination)
    if source_path.is_symlink() or not source_path.is_dir():
        raise ValueError("Evolution did not produce an experience directory")
    if destination_path.exists():
        raise ValueError(f"Frozen experience destination already exists: {destination_path}")

    digest = tree_digest(source_path)
    source_spec = ExperienceSpec(source_path, digest)
    summary = source_spec.verify()
    shutil.copytree(source_path, destination_path)
    frozen = ExperienceSpec(destination_path, digest)
    frozen.verify()
    for path in sorted(destination_path.rglob("*"), key=lambda item: item.as_posix()):
        if path.is_dir():
            path.chmod(0o555)
        elif path.is_file():
            mode = 0o555 if path.stat().st_mode & 0o111 else 0o444
            path.chmod(mode)
    destination_path.chmod(0o555)
    return {
        "path": str(destination_path.resolve()),
        "tree_sha256": digest,
        "files": summary["files"],
        "bytes": summary["bytes"],
    }
