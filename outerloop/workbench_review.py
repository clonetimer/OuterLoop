"""Review operations on verified local experiments. The browser supplies no host paths."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path

from .comparison import read_json
from .identity import sha256_bytes
from .offline_history import BUDGET, LESSON_POLICY
from .workbench import Workspace, _bytes, _directory
from .workbench_jobs import json_bytes

_DRAFT = re.compile("[a-f0-9]{16}")


def _generation(run: dict, number: int) -> dict:
    rows = run["trend"]["generations"]
    if type(number) is not int or not 1 <= number <= len(rows):
        raise ValueError("invalid generation number")
    return rows[number - 1]


def comparative(ws: Workspace, *, key, reference, generation, reference_generation):
    from .experiment_compare import compare_experiments

    if key == reference:
        raise ValueError("choose two different experiments")
    with ws.lock:
        left, right = ws.view(reference), ws.view(key)
        _generation(left, reference_generation)
        _generation(right, generation)
        result = compare_experiments(
            left["trend"], right["trend"], left_index=reference_generation, right_index=generation
        )
        return {**result, "left_name": left["name"], "right_name": right["name"]}


def _pinned(root: Path, row: dict) -> tuple[Path, int]:
    path = _directory(_directory(root / "series") / f"generation-{row['index']:03d}")
    raw = _bytes(path / "campaign-state.json")
    if sha256_bytes(raw) != row["state_sha256"]:
        raise ValueError("campaign changed during review")
    budget = read_json(raw)["frozen"].get("max_context_bytes", BUDGET)
    if type(budget) is not int or not 256 <= budget <= 32768 or budget < row["context_bytes"]:
        raise ValueError("invalid budget")
    return path, budget


def _pinned_policy(digest: str) -> bytes:
    """Replay older drafts only against the exact policy used by their campaign."""
    for resource in (LESSON_POLICY, "lesson_policy.json"):
        policy = files("outerloop").joinpath(resource).read_bytes()
        if sha256_bytes(policy) == digest:
            return policy
    raise ValueError("policy changed since campaign")


def _records(directory: Path, index: int):
    records = []
    if directory.is_symlink():
        raise ValueError("unsafe draft location")
    for item in directory.glob("*.json"):
        if not _DRAFT.fullmatch(item.stem):
            continue
        row = read_json(_bytes(item))
        if row["generation"] == index:
            records.append(
                {
                    "id": item.stem,
                    "path": row["path"],
                    "created": row["created"],
                    "draft_sha256": row["draft_sha256"],
                }
            )
    return sorted(records, key=lambda r: r["created"], reverse=True)


def lesson_operation(ws: Workspace, op: str, *, key, generation, revision, **params):
    from .lesson_draft import lesson_inventory, load_revision, preview_revision, save_revision

    with ws.lock:
        run = ws.view(key)
        if run["readonly"]:
            raise ValueError("attached experiments do not export lesson text")
        if revision != run["revision"]:
            raise ValueError("版本已变化，请刷新后重新审核")
        root = _directory(ws.root / key)
        row = _generation(run, generation)
        path, limit = _pinned(root, row)
        folder = root / "revisions"
        if folder.is_symlink():
            raise ValueError("unsafe revision folder")
        digest = row["tree_sha256"]
        policy = _pinned_policy(row["lesson_policy_sha256"])
        if op == "lessons" and not params:
            prior = _generation(run, generation - 1) if generation > 1 else None
            inventory = lesson_inventory(
                path,
                expected_tree_sha256=digest,
                previous=_pinned(root, prior)[0] if prior else None,
                previous_tree_sha256=prior["tree_sha256"] if prior else None,
            )
            return {
                **inventory,
                "drafts": _records(folder, generation),
                "max_context_bytes": limit,
                "lesson_policy_id": read_json(policy)["policy_id"],
            }

        kwargs = {"expected_tree_sha256": digest, "policy": policy, "max_context_bytes": limit}
        if op == "load_draft" and params.keys() == {"draft_id"}:
            key = params["draft_id"]
            if not isinstance(key, str) or not _DRAFT.fullmatch(key):
                raise ValueError("invalid draft ID")
            record = read_json(_bytes(folder / (key + ".json")))
            if record["generation"] != generation:
                raise ValueError("draft from another generation")
            return load_revision(
                path,
                _directory(folder / key),
                expected_draft_sha256=record["draft_sha256"],
                **kwargs,
            )
        if op not in {"preview", "save_draft"}:
            raise ValueError("unknown lesson operation")
        fields = {"path", "expected_sha256", "text"}
        if op == "save_draft":
            fields.add("expected_preview_sha256")
        if params.keys() != fields or not all(isinstance(v, str) for v in params.values()):
            raise ValueError("invalid draft submission")
        if not params["text"].strip() or len(params["text"]) > 1200:
            raise ValueError("invalid draft size")
        if op == "preview":
            return preview_revision(path, **kwargs, **params)
        folder.mkdir(exist_ok=True, mode=0o700)
        draft_id = secrets.token_hex(8)
        result = save_revision(path, output=folder / draft_id, **kwargs, **params)
        ref = {
            "generation": generation,
            "path": params["path"],
            "draft_sha256": result["draft_sha256"],
            "created": datetime.now(timezone.utc).isoformat(),
        }
        with (folder / (draft_id + ".json")).open("xb") as out:
            out.write(json_bytes(ref))
        return {**result, "id": draft_id}
