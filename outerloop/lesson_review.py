"""Offline conflict checks over sealed proposal assets, independent of evaluation data."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .campaign import require_collection
from .comparison import read_json
from .content import AssetKind, ContentAsset
from .experience import ExperienceSpec
from .experience_compose import _assets
from .experience_review import _VERSION, _inventory
from .identity import sha256_bytes, tree_digest
from .proposal import MAX_ASSET_BYTES, MAX_TOTAL_ASSET_BYTES

# A negation outside the recognized phrase is ambiguous. A longer, explicitly
# listed negative alias such as "do not check timestamps" takes precedence.
_NEGATION = re.compile(
    r"(?:\b(?:not|no|never|without|avoid|cannot)|n['’]t|不|勿|未|无须|无需|禁止|严禁|不得|不要|不能|不应|不必|未能)\s*$"
)


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise ValueError("invalid policy, rule or scope ID")
    return value


def _add_aliases(index: dict, aliases: list, meaning) -> None:
    if not isinstance(aliases, list) or not aliases:
        raise ValueError("missing aliases")
    for raw in aliases:
        if not isinstance(raw, str) or len(raw) > 200 or len(raw.splitlines()) != 1:
            raise ValueError("expected a single-line alias of at most 200 characters")
        phrase = _normalize(raw)
        if not phrase or phrase in index or len(index) >= 256:
            raise ValueError("empty, ambiguous or excessive aliases")
        index[phrase] = meaning


def _literal(phrase: str) -> str:
    # Preserve Chinese substring matches but don't match "check" in "recheck".
    word = "abcdefghijklmnopqrstuvwxyz0123456789_"
    left = r"(?<![a-z0-9_])" if phrase[0] in word else ""
    right = r"(?![a-z0-9_])" if phrase[-1] in word else ""
    return left + re.escape(phrase) + right


@dataclass(frozen=True)
class _Policy:
    policy_id: str
    digest: str
    scopes: dict[str, str]
    exclusive: set[frozenset[str]]
    actions: dict[str, tuple[str, str]]
    pattern: re.Pattern


def _policy(raw: bytes) -> _Policy:
    if not isinstance(raw, bytes) or len(raw) > 256 * 1024:
        raise ValueError("supply a policy as at most 256 KiB of JSON bytes")
    data = read_json(raw)
    if (
        set(data) != {"schema_version", "policy_id", "scopes", "exclusive_scopes", "rules"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or not isinstance(data["scopes"], dict)
        or not 1 <= len(data["scopes"]) <= 32
        or not isinstance(data["exclusive_scopes"], list)
        or not isinstance(data["rules"], list)
        or not 1 <= len(data["rules"]) <= 64
    ):
        raise ValueError("invalid lesson policy schema")
    scopes, actions, exclusive, ids = {}, {}, set(), set()
    for key, aliases in data["scopes"].items():
        _add_aliases(scopes, aliases, _identifier(key))
    for pair in data["exclusive_scopes"]:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(x, str) and x in data["scopes"] for x in pair)
            or pair[0] == pair[1]
            or frozenset(pair) in exclusive
        ):
            raise ValueError("invalid or duplicate exclusive scope pair")
        exclusive.add(frozenset(pair))
    for rule in data["rules"]:
        if not isinstance(rule, dict) or set(rule) != {"id", "require", "forbid"}:
            raise ValueError("invalid lesson rule")
        name = _identifier(rule["id"])
        if name in ids:
            raise ValueError("duplicate rule ID")
        ids.add(name)
        for side in ("require", "forbid"):
            _add_aliases(actions, rule[side], (name, side))
    for alias, (name, _) in actions.items():
        pattern = re.compile(_literal(alias))
        if any(other != name and pattern.search(text) for text, (other, _) in actions.items()):
            raise ValueError("nested aliases from different rules")
    # Match literal aliases only. Lookahead lets us flag partially overlapping
    # matches and distinguish them from a contained positive in a negative alias.
    alternatives = "|".join(_literal(p) for p in sorted(actions, key=lambda p: (-len(p), p)))
    return _Policy(
        _identifier(data["policy_id"]),
        sha256_bytes(raw),
        scopes,
        exclusive,
        actions,
        re.compile(f"(?=({alternatives}))"),
    )


def _line_actions(line: str, policy: _Policy) -> tuple[set, bool]:
    text = _normalize(line)
    result, end = set(), 0
    for match in policy.pattern.finditer(text):
        if match.end(1) <= end:
            continue
        if match.start() < end or _NEGATION.search(text, max(0, match.start() - 40), match.start()):
            return set(), True
        result.add(policy.actions[match[1]])
        end = match.end(1)
    return result, False


def _decision(findings: list[dict]) -> str:
    if any(f["reason"] == "opposite_actions" for f in findings):
        return "conflict"
    return "review" if findings else "no_listed_conflict"


def _scan(root: Path, assets: dict[str, ContentAsset], policy: _Policy) -> dict:
    # Keep one witness per (rule, side, scope). Repeated instructions do not
    # create a quadratic list of identical conflicts.
    hits = defaultdict(lambda: {"require": {}, "forbid": {}})
    findings = []
    exclusive_pairs = 0
    total_bytes = 0
    for path, asset in sorted(assets.items()):
        raw = (root / path).read_bytes()
        total_bytes += len(raw)
        if (
            len(raw) > MAX_ASSET_BYTES
            or total_bytes > MAX_TOTAL_ASSET_BYTES
            or sha256_bytes(raw) != asset.sha256
        ):
            raise ValueError("changed or oversized lesson asset")
        scope = policy.scopes.get(_normalize(asset.applicability))
        source = {
            "path": path,
            "asset_sha256": asset.sha256,
            "scope": scope,
            "applicability_sha256": sha256_bytes(asset.applicability.encode()),
        }
        if scope is None:
            findings.append({"reason": "unknown_scope", "locations": [source]})
            continue
        covered = ambiguous = False
        for number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
            actions, uncertain = _line_actions(line, policy)
            if uncertain and not ambiguous:
                ambiguous = True
                findings.append(
                    {"reason": "ambiguous_action", "locations": [source | {"line": number}]}
                )
            for rule, side in sorted(actions):
                covered = True
                witness = hits[rule][side].setdefault(
                    scope, source | {"line": number, "action": side, "matched_lines": 0}
                )
                witness["matched_lines"] += 1
        if not covered and not ambiguous and asset.kind == AssetKind.EXPERIENCE:
            findings.append({"reason": "unmapped_lesson", "locations": [source]})

    for rule, groups in sorted(hits.items()):
        for left, positive in sorted(groups["require"].items()):
            for right, negative in sorted(groups["forbid"].items()):
                if frozenset((left, right)) in policy.exclusive:
                    exclusive_pairs += 1
                    continue
                if len(findings) >= 1024:
                    raise ValueError("too many scope combinations for one review")
                findings.append(
                    {
                        "reason": "opposite_actions" if left == right else "possible_scope_overlap",
                        "rule_id": rule,
                        "locations": [positive, negative],
                    }
                )
    if not hits and not findings:
        findings.append({"reason": "no_rule_coverage", "locations": []})
    return {
        "decision": _decision(findings),
        "passed": not findings,
        "matched_rule_ids": sorted(hits),
        "asset_count": len(assets),
        "findings": findings,
        "exclusive_pairs": exclusive_pairs,
    }


def _review(root: Path, expected: str, policy: _Policy) -> dict:
    ExperienceSpec(root, expected).verify()
    receipt = read_json((root / "metadata/proposal.json").read_bytes())
    version, parent = receipt.get("version"), receipt.get("parent_version")
    if (
        receipt.get("status") != "candidate_not_approved"
        or not isinstance(version, str)
        or not _VERSION.fullmatch(version)
        or (
            parent is not None
            and (not isinstance(parent, str) or not _VERSION.fullmatch(parent) or parent == version)
        )
    ):
        raise ValueError("invalid proposal version or status")
    entry = {"version": version, "tree_sha256": expected, "assets": _inventory(root)}
    try:
        assets = _assets(root, entry)
    except KeyError as exc:
        raise ValueError("incomplete proposal metadata") from exc
    if len({path.casefold() for path in assets}) != len(assets):
        raise ValueError("ambiguous asset paths")
    result = _scan(root, assets, policy)
    if tree_digest(root) != expected:
        raise ValueError("frozen content changed during lesson review")
    return {
        "schema_version": 1,
        "version": version,
        "parent_version": parent,
        "policy_id": policy.policy_id,
        "policy_sha256": policy.digest,
        "tree_sha256": expected,
        **result,
    }


def review_frozen_lessons(root: str | Path, *, expected_tree_sha256: str, policy: bytes) -> dict:
    """Check the host-pinned candidate before R1 without reading any evaluator workspace."""
    return _review(Path(root), expected_tree_sha256, _policy(policy))


def review_lessons(campaigns: Sequence[str | Path], *, policy: bytes) -> dict:
    """Inspect coexisting assets independently per generation, including pre-R1 stops."""
    if not 1 <= len(campaigns) <= 100:
        raise ValueError("supply 1 to 100 campaigns")
    compiled = _policy(policy)
    reports, seen = [], set()
    for path in campaigns:
        directory = Path(path)
        if directory.is_symlink() or (directory / "collected").is_symlink():
            raise ValueError("invalid campaign directory")
        root = directory / "frozen_experience"
        receipt_path = directory / "collected/collection.json"
        receipt = require_collection(receipt_path, root)
        if read_json(receipt_path.read_bytes()) != receipt:
            raise ValueError("collection receipt changed during lesson review")
        entry = _review(root, receipt["experience_tree_sha256"], compiled)
        if not reports:
            seen.add(entry["parent_version"])
        elif entry["parent_version"] != reports[-1]["version"]:
            raise ValueError("campaigns must follow parent_version order")
        if entry["version"] in seen:
            raise ValueError("duplicate or cyclic proposal version")
        seen.add(entry["version"])
        reports.append(entry)
    return {
        "schema_version": 1,
        "policy_id": compiled.policy_id,
        "policy_sha256": compiled.digest,
        "generations": reports,
        "passed": all(r["passed"] for r in reports),
        "decision": _decision([f for r in reports for f in r["findings"]]),
    }


def add_lesson_parser(commands) -> None:
    parser = commands.add_parser("lesson-review", help="check lessons against offline action rules")
    parser.add_argument("--campaigns", nargs="+", type=Path, required=True, help="oldest first")
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)


def run_lesson_review(args: argparse.Namespace) -> int:
    try:
        if any(
            p.resolve().is_relative_to(root.resolve())
            for root in args.campaigns
            for p in (args.output, args.policy)
        ):
            raise ValueError("keep policy and output outside campaign directories")
        if (
            args.policy.is_symlink()
            or not args.policy.is_file()
            or args.policy.stat().st_size > 256 * 1024
        ):
            raise ValueError("expected an independent regular policy file of at most 256 KiB")
        report = review_lessons(args.campaigns, policy=args.policy.read_bytes())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, sort_keys=True)
            handle.write("\n")
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        print(f"lesson-review: {exc}", file=sys.stderr)
        return 3
    print(f"decision={report['decision']} generations={len(report['generations'])}")
    return 0 if report["passed"] else 3
