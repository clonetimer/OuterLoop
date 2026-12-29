"""Read-only checks on the exact external context used by completed campaigns."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from .campaign import require_collection
from .comparison import read_json
from .experience import INSTRUCTION_FILES
from .identity import sha256_bytes, tree_digest
from .inspect_runtime import _experience_instructions
from .paired import compare_rows

_PROVENANCE = (
    "task_fingerprint",
    "task_revision",
    "scorer_revision",
    "model_spec",
    "run_config_sha256",
)
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _inventory(root: Path) -> dict[str, str]:
    """Index only files used by the Inspect renderer. Keep their raw bytes private."""
    files = [root / name for name in INSTRUCTION_FILES if (root / name).is_file()]
    files.extend((root / "skills").glob("*/SKILL.md"))
    for folder in ("instructions", "knowledge", "policies", "experience"):
        files.extend((root / folder).rglob("*.md"))
    return {
        path.relative_to(root).as_posix(): sha256_bytes(path.read_bytes()) for path in sorted(files)
    }


def _campaign(directory: Path) -> tuple[dict, dict]:
    state_path = directory / "campaign-state.json"
    root = directory / "frozen_experience"
    if directory.is_symlink() or state_path.is_symlink() or not state_path.is_file():
        raise ValueError("campaign state is missing or unsafe")
    state_bytes = state_path.read_bytes()
    state = read_json(state_bytes)
    if (
        not isinstance(state, dict)
        or state.get("status") != "completed"
        or state.get("phase") != "paired_verified"
        or not isinstance(state.get("frozen"), dict)
    ):
        raise ValueError("review requires a completed, paired campaign")
    if (directory / "collected").is_symlink():
        raise ValueError("campaign collection directory is unsafe")
    receipt = require_collection(directory / "collected" / "collection.json", root)
    digest = state["frozen"].get("tree_sha256")
    if receipt != state.get("collection") or receipt["experience_tree_sha256"] != digest:
        raise ValueError("collection and frozen state do not match")

    # The renderer invokes ExperienceSpec.verify and includes headings, separators and prefix.
    context = _experience_instructions(root).encode("utf-8")
    context_hash = sha256_bytes(context)
    if not isinstance(state.get("r1"), dict):
        raise TypeError("missing R1 run")
    if state["r1"].get("instructions_sha256") not in (None, context_hash):
        raise ValueError("R1 instructions differ from the rendered experience")
    version = parent = None
    proposal_path = root / "metadata" / "proposal.json"
    if proposal_path.exists():
        proposal = read_json(proposal_path.read_bytes())
        if not isinstance(proposal, dict) or proposal.get("status") != "candidate_not_approved":
            raise ValueError("invalid frozen proposal")
        version, parent = proposal.get("version"), proposal.get("parent_version")
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError("invalid proposal version")
        if parent is not None and (
            not isinstance(parent, str) or not _VERSION.fullmatch(parent) or parent == version
        ):
            raise ValueError("invalid proposal parent_version")
    assets = _inventory(root)
    if tree_digest(root) != digest:
        raise ValueError("experience changed during review")
    return {
        "version": version,
        "parent_version": parent,
        "state_sha256": sha256_bytes(state_bytes),
        "tree_sha256": digest,
        "context_bytes": len(context),
        "context_sha256": context_hash,
        "r1_context_hash_recorded": state["r1"].get("instructions_sha256") is not None,
        "assets": assets,
    }, state


def _validated_rows(states: list[dict], *, allow_first: bool = False) -> list[list[dict]]:
    if len(states) < 2 and not (allow_first and len(states) == 1):
        raise ValueError("retention requires at least two generations")
    rows = []
    sessions = set()
    for state in states:
        r1 = state["r1"]
        r0 = state.get("r0")
        if not isinstance(r0, dict) or r0.get("name") != "R0" or r1.get("name") != "R1":
            raise ValueError("retention requires both campaign arms")
        if not r1.get("instructions_sha256") or r1.get("model_spec") == "task-bound":
            raise ValueError("retention requires recorded R1 instructions and an explicit model")
        for field in _PROVENANCE:
            value = r1.get(field)
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != states[0]["r1"][field]
                or value != r0.get(field)
            ):
                raise ValueError(f"missing or mismatched R1 provenance: {field}")
        for arm in (r0, r1):
            session = arm.get("session_id")
            if not isinstance(session, str) or not session.strip() or session in sessions:
                raise ValueError("missing or repeated campaign session")
            sessions.add(session)
        paired = state.get("paired_report")
        items = paired.get("per_item") if isinstance(paired, dict) else None
        if (
            not isinstance(items, list)
            or not items
            or any(
                type(n) is not int or len(items) != n
                for n in (r0.get("n_items"), r1.get("n_items"), paired.get("n_pairs"))
            )
        ):
            raise ValueError("missing or incomplete per-item R1 scores")
        current, baseline = [], []
        for item in items:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("item_id"), str)
                or not item["item_id"].strip()
                or any(
                    type(item.get(field)) not in (float, int) or not 0 <= item[field] <= 1
                    for field in ("with", "without")
                )
                or not isinstance(item.get("critical"), bool)
            ):
                raise ValueError("invalid R1 score row")
            common = {"item_id": item["item_id"], "critical": item["critical"]}
            current.append({**common, "score": item["with"]})
            baseline.append({**common, "score": item["without"]})
        replay = asdict(compare_rows(current, baseline))
        replay["per_item"] = list(replay["per_item"])
        # Plain dict equality treats false and 0 as equal, hiding malformed summaries.
        if json.dumps(replay, sort_keys=True) != json.dumps(paired, sort_keys=True):
            raise ValueError("paired summary does not reproduce from campaign rows")
        if rows and [r["item_id"] for r in current] != [r["item_id"] for r in rows[0]]:
            raise ValueError("campaigns must contain the same item_id set")
        rows.append(current)
    return rows


def _retention(generations: list[dict], states: list[dict]) -> list[dict]:
    rows = _validated_rows(states)
    results = []
    for generation, previous in zip(generations[:-1], rows[:-1], strict=True):
        comparison = compare_rows(rows[-1], previous)
        results.append(
            {
                "reference_version": generation["version"],
                "n_pairs": comparison.n_pairs,
                "mean_delta": comparison.mean_delta,
                "regressed": comparison.regressed,
                "critical_regressions": comparison.critical_regressions,
                "declines": [
                    {
                        "item_id": item["item_id"],
                        "delta": item["delta"],
                        "critical": item["critical"],
                    }
                    for item in comparison.per_item
                    if item["delta"] < 0
                ],
            }
        )
    return results


def _campaign_chain(campaigns: Sequence[str | Path]) -> tuple[list[dict], list[dict]]:
    """Read each state once and verify frozen packages and their linear ancestry."""
    if not 1 <= len(campaigns) <= 100:
        raise ValueError("supply between 1 and 100 campaigns")
    generations, states = [], []
    seen = set()
    for directory in campaigns:
        entry, state = _campaign(Path(directory))
        version = entry["version"]
        if len(campaigns) > 1 and version is None:
            raise ValueError("multi-generation review requires versioned proposal metadata")
        if generations and entry["parent_version"] != generations[-1]["version"]:
            raise ValueError("campaigns must follow parent_version order without gaps")
        if version in seen or (generations and version == generations[0]["parent_version"]):
            raise ValueError("repeated or cyclic version")
        seen.add(version)
        generations.append(entry)
        states.append(state)
    return generations, states


def review_experience(
    campaigns: Sequence[str | Path], *, max_context_bytes: int, check_retention: bool = False
) -> dict:
    """Review the last candidate against an ordered, contiguous history. Never activate it."""
    if type(max_context_bytes) is not int or max_context_bytes <= 0:
        raise ValueError("max_context_bytes must be a positive integer")
    if not isinstance(check_retention, bool):
        raise TypeError("check_retention must be boolean")
    generations, states = _campaign_chain(campaigns)
    latest = generations[-1]
    current = latest["assets"]
    parent = generations[-2]["assets"] if len(generations) > 1 else {}
    changed = sorted(
        path for path in current.keys() & parent.keys() if current[path] != parent[path]
    )
    removed = sorted(parent.keys() - current.keys())
    older_paths = {path for entry in generations[:-2] for path in entry["assets"]}
    restored = sorted((current.keys() - parent.keys()) & older_paths)
    by_digest = defaultdict(list)
    history = defaultdict(list)
    for path, digest in current.items():
        by_digest[digest].append(path)
    for entry in generations[:-1]:
        for path, digest in entry["assets"].items():
            if digest in by_digest:
                history[digest].append({"version": entry["version"], "path": path})
    duplicates = {digest: paths for digest, paths in by_digest.items() if len(paths) > 1}
    reused = {
        digest: {"current_paths": by_digest[digest], "previous": locations}
        for digest, locations in history.items()
    }
    excess = max(0, latest["context_bytes"] - max_context_bytes)
    retention = _retention(generations, states) if check_retention else None
    reasons = []
    if excess:
        reasons.append("context_budget_exceeded")
    if duplicates:
        reasons.append("duplicate_content")
    if changed:
        reasons.append("changed_paths")
    if removed:
        reasons.append("removed_paths")
    if restored:
        reasons.append("restored_paths")
    if retention and any(row["regressed"] for row in retention):
        reasons.append("historical_regression")
    return {
        "schema_version": 1,
        "generations": generations,
        "max_context_bytes": max_context_bytes,
        "excess_bytes": excess,
        "duplicate_groups": duplicates,
        "historical_reuse": reused,
        "changed_paths": changed,
        "removed_paths": removed,
        "restored_paths": restored,
        "retention": retention,
        "review_reasons": reasons,
        "review_required": bool(reasons),
    }


def add_experience_review_parser(commands) -> None:
    parser = commands.add_parser(
        "experience-review", help="review frozen content across generations"
    )
    parser.add_argument("--campaigns", nargs="+", type=Path, required=True, help="oldest first")
    parser.add_argument("--max-context-bytes", type=int, required=True)
    parser.add_argument("--check-retention", action="store_true")
    parser.add_argument("--output", type=Path, required=True)


def run_experience_review(args: argparse.Namespace) -> int:
    try:
        if any(args.output.resolve().is_relative_to(path.resolve()) for path in args.campaigns):
            raise ValueError("write the review outside every input campaign")
        result = review_experience(
            args.campaigns,
            max_context_bytes=args.max_context_bytes,
            check_retention=args.check_retention,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, sort_keys=True, indent=2)
            handle.write("\n")
    except (OSError, ValueError, TypeError) as exc:
        print(f"experience-review: {exc}", file=sys.stderr)
        return 3
    print(f"review_required={result['review_required']} excess_bytes={result['excess_bytes']}")
    return 3 if result["review_required"] else 0
