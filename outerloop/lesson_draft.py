"""Inspect sealed experience files and prepare an isolated, review-only edit."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from difflib import unified_diff
from pathlib import Path
from tempfile import TemporaryDirectory

from .campaign import require_collection
from .comparison import read_json
from .content import AssetKind, ContentAsset
from .evidence import _evidence_path
from .experience import ExperienceSpec
from .experience_compose import _assets
from .experience_review import _VERSION, _inventory
from .identity import sha256_bytes, tree_digest
from .inspect_runtime import _experience_instructions
from .lesson_review import review_frozen_lessons
from .proposal import MAX_ASSET_BYTES, MAX_TOTAL_ASSET_BYTES


@dataclass(frozen=True)
class _Source:
    version: str
    parent: str | None
    assets: dict[str, ContentAsset]
    data: dict[str, bytes]

    @property
    def lessons(self):
        return {k: a for k, a in self.assets.items() if a.kind == AssetKind.EXPERIENCE}


def _source(campaign: str | Path, digest: str) -> _Source:
    """Use the independent host receipt and caller's pin. Never read scores or evidence."""
    base = Path(campaign)
    root = base / "frozen_experience"
    collection = base / "collected"
    if base.is_symlink() or collection.is_symlink():
        raise ValueError("unsafe campaign path")
    receipt_path = collection / "collection.json"
    receipt = require_collection(receipt_path, root)
    if read_json(receipt_path.read_bytes()) != receipt:
        raise ValueError("collection receipt changed while reading")
    if receipt["experience_tree_sha256"] != digest:
        raise ValueError("host collection differs from pinned tree")
    ExperienceSpec(root, digest).verify()
    meta = read_json((root / "metadata/proposal.json").read_bytes())
    version, parent = meta.get("version"), meta.get("parent_version")
    if (
        meta.get("status") != "candidate_not_approved"
        or not isinstance(version, str)
        or not _VERSION.fullmatch(version)
        or (
            parent is not None
            and (not isinstance(parent, str) or not _VERSION.fullmatch(parent) or parent == version)
        )
    ):
        raise ValueError("invalid frozen proposal")
    entry = {"version": version, "tree_sha256": digest, "assets": _inventory(root)}
    try:
        assets = _assets(root, entry)
    except KeyError as exc:
        raise ValueError("missing proposal metadata") from exc
    if len({p.casefold() for p in assets}) != len(assets):
        raise ValueError("case-ambiguous proposal paths")
    data = {name: (root / _evidence_path(name)).read_bytes() for name in assets}
    if (
        sum(map(len, data.values())) > MAX_TOTAL_ASSET_BYTES
        or any(
            len(raw) > MAX_ASSET_BYTES or sha256_bytes(raw) != assets[name].sha256
            for name, raw in data.items()
        )
        or tree_digest(root) != digest
    ):
        raise ValueError("oversized or changed proposal")
    return _Source(version, parent, assets, data)


def _diff(path: str, before: str, after: str) -> str:
    if before == after:
        return ""
    # Limit sequence matching on repetitive files. The fallback keeps all changes.
    if before.count("\n") + after.count("\n") > 4096:
        old_count = before.count("\n") + 1 if before else 0
        new_count = after.count("\n") + 1 if after else 0
        lines = [
            f"--- a/{path}",
            f"+++ b/{path}",
            f"@@ -1,{old_count} +1,{new_count} @@",
        ]
        if before:
            lines.append("-" + before.replace("\n", "\n-"))
        if after:
            lines.append("+" + after.replace("\n", "\n+"))
        return "\n".join(lines)
    return "\n".join(
        unified_diff(
            before.split("\n") if before else [],
            after.split("\n") if after else [],
            fromfile="a/" + path,
            tofile="b/" + path,
            lineterm="",
        )
    )


def lesson_inventory(
    campaign: str | Path,
    *,
    expected_tree_sha256: str,
    previous: str | Path | None = None,
    previous_tree_sha256: str | None = None,
) -> dict:
    """Compare only declared experience assets against the optional pinned parent."""
    if (previous is None) != (previous_tree_sha256 is None):
        raise ValueError("supply both the previous campaign and its tree digest")
    now = _source(campaign, expected_tree_sha256)
    old = _source(previous, previous_tree_sha256) if previous is not None else None
    if old and (old.version != now.parent or old.parent == now.version):
        raise ValueError("previous campaign is not the direct parent")
    current, prior = now.lessons, old.lessons if old else {}
    rows = []
    for name in sorted(current.keys() | prior.keys()):
        a, b = prior.get(name), current.get(name)
        left = old.data[name].decode() if a else None
        right = now.data[name].decode() if b else None
        if not a:
            change = "added"
        elif not b:
            change = "removed"
        elif (a.sha256, a.applicability) != (b.sha256, b.applicability):
            change = "modified"
        else:
            change = "unchanged"
        rows.append(
            {
                "path": name,
                "change": change,
                "sha256": b.sha256 if b else None,
                "text": right,
                "previous_sha256": a.sha256 if a else None,
                "previous_text": left,
                "applicability": b.applicability if b else None,
                "previous_applicability": a.applicability if a else None,
                "diff": _diff(name, left or "", right or ""),
            }
        )
    return {
        "version": now.version,
        "parent_version": now.parent,
        "tree_sha256": expected_tree_sha256,
        "previous_tree_sha256": previous_tree_sha256,
        "lessons": rows,
    }


def _json(data: dict) -> bytes:
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def preview_revision(
    campaign: str | Path,
    *,
    expected_tree_sha256: str,
    path: str,
    expected_sha256: str,
    text: str,
    policy: bytes,
    max_context_bytes: int,
) -> dict:
    """Replay the real lesson check and renderer on an ephemeral typed package."""
    if type(max_context_bytes) is not int or max_context_bytes < 1:
        raise ValueError("expected a positive integer byte budget")
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        raise ValueError("a nonempty UTF-8 lesson is required")
    raw = text.encode()
    if len(raw) > MAX_ASSET_BYTES:
        raise ValueError("oversized replacement")
    source = _source(campaign, expected_tree_sha256)
    if not isinstance(path, str) or path not in source.lessons:
        raise ValueError("select an existing canonical experience path")
    if expected_sha256 != source.assets[path].sha256 or raw == source.data[path]:
        raise ValueError("stale lesson digest or unchanged text")
    before = source.data[path].decode()
    revised_sha256 = sha256_bytes(raw)
    # Only materialize the typed assets required by the renderer. Reconstruct a
    # minimal receipt for the local check without copying any evaluator metadata.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        rows = []
        for name, asset in source.assets.items():
            data = raw if name == path else source.data[name]
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            rows.append(asdict(asset) | {"sha256": sha256_bytes(data)})
        (root / "metadata").mkdir()
        (root / "metadata/proposal.json").write_bytes(
            _json(
                {
                    "version": source.version,
                    "parent_version": source.parent,
                    "status": "candidate_not_approved",
                    "assets": rows,
                }
            )
        )
        digest = tree_digest(root)
        review = review_frozen_lessons(root, expected_tree_sha256=digest, policy=policy)
        context = _experience_instructions(root).encode()
    if tree_digest(Path(campaign) / "frozen_experience") != expected_tree_sha256:
        raise ValueError("source changed during preview")
    budget_passed = len(context) <= max_context_bytes
    result = {
        "version": source.version,
        "tree_sha256": expected_tree_sha256,
        "path": path,
        "original_sha256": expected_sha256,
        "revised_sha256": revised_sha256,
        "diff": _diff(path, before, text),
        "context_sha256": sha256_bytes(context),
        "context_bytes": len(context),
        "max_context_bytes": max_context_bytes,
        "budget_passed": budget_passed,
        "review": review,
        "passed": budget_passed and review["passed"] is True,
    }
    return result | {"preview_sha256": sha256_bytes(_json(result))}


def _manifest(preview: dict) -> bytes:
    return _json(
        {
            "schema_version": 1,
            "status": "pending_review",
            "policy_sha256": preview["review"]["policy_sha256"],
            **{
                key: preview[key]
                for key in (
                    "version",
                    "path",
                    "tree_sha256",
                    "original_sha256",
                    "revised_sha256",
                    "preview_sha256",
                    "context_sha256",
                    "context_bytes",
                    "max_context_bytes",
                )
            },
        }
    )


def _check_directory(directory: Path, campaign: Path) -> None:
    if ".." in directory.parts:
        raise ValueError("keep drafts separate from all campaign inputs")
    absolute = directory.absolute()
    parents = [absolute, *absolute.parents]
    if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in parents):
        raise ValueError("draft directory cannot follow a symlink")
    if absolute.resolve().is_relative_to(campaign.resolve()):
        raise ValueError("keep drafts separate from all campaign inputs")
    for folder in parents:
        if folder.name.casefold() in {
            "series",
            "registry",
            "synthetic-registry",
            "frozen_experience",
        } or any(
            (folder / name).exists()
            for name in (
                "content-manifest.json",
                "campaign-state.json",
                "series-state.json",
                "active.json",
                "activation-history.jsonl",
            )
        ):
            raise ValueError("drafts cannot be inside a series or registry")


def save_revision(
    campaign: str | Path,
    *,
    expected_tree_sha256: str,
    path: str,
    expected_sha256: str,
    text: str,
    policy: bytes,
    max_context_bytes: int,
    output: Path,
    expected_preview_sha256: str,
) -> dict:
    """Recheck the exact preview and write only the changed lesson and a pending manifest."""
    output = Path(output)
    _check_directory(output, Path(campaign))
    if output.exists():
        raise FileExistsError("refusing to replace an existing draft")
    preview = preview_revision(
        campaign,
        expected_tree_sha256=expected_tree_sha256,
        path=path,
        expected_sha256=expected_sha256,
        text=text,
        policy=policy,
        max_context_bytes=max_context_bytes,
    )
    if not preview["passed"] or expected_preview_sha256 != preview["preview_sha256"]:
        raise ValueError("preview blocked or changed since review")
    raw = _manifest(preview)
    output.parent.mkdir(parents=True, exist_ok=True)
    _check_directory(output, Path(campaign))
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "draft"
        stage.mkdir(mode=0o700)
        (stage / "lesson.md").write_bytes(text.encode())
        (stage / "draft.json").write_bytes(raw)
        if output.exists() or output.is_symlink():
            raise FileExistsError("draft destination appeared during save")
        stage.rename(output)
    return preview | {"status": "pending_review", "draft_sha256": sha256_bytes(raw)}


def load_revision(
    campaign: str | Path,
    directory: str | Path,
    *,
    expected_tree_sha256: str,
    expected_draft_sha256: str,
    policy: bytes,
    max_context_bytes: int,
) -> dict:
    """Verify the saved edit against an external pin and replay it on the sealed input."""
    directory = Path(directory)
    _check_directory(directory, Path(campaign))
    if (
        not directory.is_dir()
        or {f.name for f in directory.iterdir()} != {"lesson.md", "draft.json"}
        or any(f.is_symlink() or not f.is_file() for f in directory.iterdir())
        or (directory / "lesson.md").stat().st_size > MAX_ASSET_BYTES
        or (directory / "draft.json").stat().st_size > MAX_ASSET_BYTES
    ):
        raise ValueError("invalid draft directory")
    raw = (directory / "draft.json").read_bytes()
    if sha256_bytes(raw) != expected_draft_sha256:
        raise ValueError("draft manifest digest mismatch")
    data = read_json(raw)
    text = (directory / "lesson.md").read_bytes().decode()
    preview = preview_revision(
        campaign,
        expected_tree_sha256=expected_tree_sha256,
        path=data.get("path"),
        expected_sha256=data.get("original_sha256"),
        text=text,
        policy=policy,
        max_context_bytes=max_context_bytes,
    )
    if not preview["passed"] or _manifest(preview) != raw:
        raise ValueError("draft does not reproduce")
    return preview | {
        "text": text,
        "status": "pending_review",
        "draft_sha256": expected_draft_sha256,
    }


def load_reviewed_revision(
    campaign: str | Path,
    directory: str | Path,
    *,
    expected_tree_sha256: str,
    expected_draft_sha256: str,
    expected_parent_version: str,
    approval_record: str,
    policy: bytes,
    max_context_bytes: int,
) -> dict[str, str]:
    """Release one edited lesson as proposal input after an independent review."""
    if not isinstance(approval_record, str) or not approval_record.strip():
        raise PermissionError("explicit draft approval is required")
    result = load_revision(
        campaign,
        directory,
        expected_tree_sha256=expected_tree_sha256,
        expected_draft_sha256=expected_draft_sha256,
        policy=policy,
        max_context_bytes=max_context_bytes,
    )
    if result["version"] != expected_parent_version:
        raise ValueError("draft parent version mismatch")
    return {result["path"]: result["text"]}
