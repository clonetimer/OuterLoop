"""Build an auditable, proposal-only context from sealed generations."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from .comparison import read_json
from .content import AssetKind, ContentAsset
from .evidence import EvidenceSnapshot
from .experience_review import _campaign_chain, _inventory
from .identity import safe_relative, sha256_bytes, tree_digest
from .inspect_runtime import _experience_instructions
from .proposal import MAX_ASSET_BYTES, MAX_ASSETS, MAX_TOTAL_ASSET_BYTES
from .token_budget import TokenBudget


def _assets(root: Path, entry: dict) -> dict[str, ContentAsset]:
    receipt = read_json((root / "metadata/proposal.json").read_bytes())
    result, ids = {}, set()
    if not isinstance(receipt.get("assets"), list) or not 1 <= len(receipt["assets"]) <= MAX_ASSETS:
        raise ValueError("invalid proposal asset count")
    for row in receipt["assets"]:
        if not isinstance(row, dict) or not all(
            isinstance(v, str) and v.strip() for v in row.values()
        ):
            raise ValueError("invalid asset metadata")
        asset = ContentAsset(**(row | {"kind": AssetKind(row["kind"])}))
        asset.validate()
        path = asset.path
        if (
            asset.version != entry["version"]
            or safe_relative(path).as_posix() != path
            or "\\" in path
            or ":" in path
            or path in result
            or asset.asset_id in ids
            or entry["assets"].get(path) != asset.sha256
        ):
            raise ValueError(f"ambiguous or mismatched proposal asset: {path}")
        result[path] = asset
        ids.add(asset.asset_id)
    if result.keys() != entry["assets"].keys():
        raise ValueError("injected content is missing from proposal metadata")
    if tree_digest(root) != entry["tree_sha256"]:
        raise ValueError("source changed while reading proposal")
    return result


def _select(
    history: dict[str, dict[str, ContentAsset]],
    select: Sequence[str],
    protect: Sequence[str],
    prefer: Sequence[str],
    exclude: Sequence[str],
) -> tuple[list[ContentAsset], set[str], list[dict]]:
    latest = history[next(reversed(history))]
    chosen = dict(latest)
    explicit = set()
    for choice in select:
        version, sep, path = choice.partition(":")
        asset = history.get(version, {}).get(path)
        if not sep or not asset or asset.kind != AssetKind.EXPERIENCE or path in explicit:
            raise ValueError(f"invalid or duplicate experience selection: {choice}")
        chosen[path] = asset
        explicit.add(path)
    for paths in (protect, prefer, exclude):
        if len(set(paths)) != len(paths) or any(
            p not in chosen or chosen[p].kind != AssetKind.EXPERIENCE for p in paths
        ):
            raise ValueError("unknown, duplicated or non-experience path in selection policy")
    if set(exclude) & (set(protect) | set(prefer) | explicit):
        raise ValueError("cannot exclude a protected, selected or preferred path")
    required = explicit | set(protect)
    omitted = []
    for path in sorted(exclude):
        omitted.append({"path": path, "reason": "explicit_exclusion"})
        del chosen[path]
    for path, asset in chosen.items():
        if asset.kind != AssetKind.EXPERIENCE:
            required.add(path)
            continue
        variants = {
            (assets[path].sha256, assets[path].applicability)
            for assets in history.values()
            if path in assets
        }
        if len(variants) > 1 and path not in explicit:
            raise ValueError(
                f"resolve changed experience with --select VERSION:{path} or --exclude {path}"
            )
    if len({p.casefold() for p in chosen}) != len(chosen):
        raise ValueError("case-ambiguous output paths")
    priority = {path: i for i, path in enumerate(prefer)}
    order = sorted(chosen, key=lambda p: (p not in required, priority.get(p, len(prefer)), p))
    return [chosen[p] for p in order], required, omitted


def compose_experience(
    campaigns: Sequence[str | Path],
    *,
    output: Path,
    max_context_bytes: int,
    select: Sequence[str] = (),
    protect: Sequence[str] = (),
    prefer: Sequence[str] = (),
    exclude: Sequence[str] = (),
    fit_budget: bool = False,
    token_budget: TokenBudget | None = None,
) -> dict:
    """Select from typed content only. Never rank or expose evaluator scores."""
    if type(max_context_bytes) is not int or max_context_bytes <= 0 or type(fit_budget) is not bool:
        raise ValueError("a positive byte budget and boolean fit_budget are required")
    if output.exists() or output.is_symlink():
        raise FileExistsError("refusing to replace existing output")
    if any(output.resolve().is_relative_to(Path(root).resolve()) for root in campaigns):
        raise ValueError("composition must be outside all campaigns")
    entries, states = _campaign_chain(campaigns)
    model = states[-1]["r1"].get("model_spec")
    if token_budget is not None and (
        not isinstance(token_budget, TokenBudget) or model != token_budget.model_spec
    ):
        raise ValueError("token budget model does not match the parent campaign")
    if any(not entry["version"] for entry in entries):
        raise ValueError("composition requires versioned proposals")
    roots = {
        e["version"]: Path(root) / "frozen_experience"
        for root, e in zip(campaigns, entries, strict=True)
    }
    history = {e["version"]: _assets(roots[e["version"]], e) for e in entries}
    ordered, required, omitted = _select(history, select, protect, prefer, exclude)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "context"
        root = stage / "current_content"
        root.mkdir(parents=True)
        canonical = {}
        retained = {}
        size = 0
        receipt = None
        # Root instructions must exist for every call to the actual Inspect renderer.
        ordered.sort(key=lambda asset: asset.kind != AssetKind.INSTRUCTIONS)
        for asset in ordered:
            path = asset.path
            pinned = path in required
            key = (asset.sha256, asset.applicability)
            if not pinned and key in canonical:
                omitted.append({"path": path, "reason": "duplicate", "kept": canonical[key]})
                continue
            raw = (roots[asset.version] / path).read_bytes()
            if sha256_bytes(raw) != asset.sha256 or len(raw) > MAX_ASSET_BYTES:
                raise ValueError(f"source changed or oversized asset: {path}")
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            reason = None
            measurement = None
            if len(retained) >= MAX_ASSETS or size + len(raw) > MAX_TOTAL_ASSET_BYTES:
                reason = "budget"
            else:
                text = _experience_instructions(root)
                if len(text.encode()) > max_context_bytes:
                    reason = "budget"
                elif token_budget is not None:
                    # Count the combined prompt. Per-file counts miss token boundaries.
                    measurement = token_budget.measure(text, model_spec=model)
                    if not measurement["passed"]:
                        reason = "token_budget"
            if reason:
                if pinned or not fit_budget:
                    raise ValueError(f"budget exceeded at {path}, no content written")
                dest.unlink()
                omitted.append({"path": path, "reason": reason})
                continue
            receipt = measurement
            size += len(raw)
            if asset.kind == AssetKind.EXPERIENCE:
                canonical.setdefault(key, path)
            retained[path] = {
                "source_version": asset.version,
                "sha256": asset.sha256,
                "kind": asset.kind.value,
                "protected": pinned,
                "applicability_sha256": sha256_bytes(asset.applicability.encode()),
            }
        rendered = _experience_instructions(root).encode()
        plan = {
            "schema_version": 1,
            "status": "proposal_input_only",
            "parent_version": entries[-1]["version"],
            "source_trees": {e["version"]: e["tree_sha256"] for e in entries},
            "selection": {
                "select": list(select),
                "exclude": list(exclude),
                "protect": list(protect),
                "prefer": list(prefer),
                "fit_budget": fit_budget,
            },
            "max_context_bytes": max_context_bytes,
            "context_bytes": len(rendered),
            "context_sha256": sha256_bytes(rendered),
            "tree_sha256": tree_digest(root),
            "retained": retained,
            "omitted": omitted,
        }
        if token_budget is not None:
            if receipt is None or receipt["context_sha256"] != plan["context_sha256"]:
                raise ValueError("token measurement does not match the final context")
            plan["token_budget"] = receipt
        (stage / "plan.json").write_bytes(
            (json.dumps(plan, sort_keys=True, indent=2) + "\n").encode()
        )
        stage.rename(output)
    return plan


def add_composed_content(
    snapshot: EvidenceSnapshot,
    directory: Path,
    *,
    expected_plan_sha256: str,
    expected_parent_version: str,
    token_budget: TokenBudget | None = None,
) -> None:
    """Import only verified asset bytes into a fresh evidence builder, before freeze."""
    root, path = directory / "current_content", directory / "plan.json"
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("invalid composition directory")
    raw = path.read_bytes()
    if sha256_bytes(raw) != expected_plan_sha256:
        raise ValueError("reviewed plan digest mismatch")
    plan = read_json(raw)
    if (
        plan["status"] != "proposal_input_only"
        or plan["parent_version"] != expected_parent_version
        or tree_digest(root) != plan["tree_sha256"]
    ):
        raise ValueError("invalid composition, tree or parent version")
    rendered = _experience_instructions(root).encode()
    if (
        sha256_bytes(rendered) != plan["context_sha256"]
        or len(rendered) != plan["context_bytes"]
        or len(rendered) > plan["max_context_bytes"]
    ):
        raise ValueError("composed context failed verification")
    if "token_budget" in plan or token_budget is not None:
        recorded = plan.get("token_budget")
        if not isinstance(token_budget, TokenBudget) or not isinstance(recorded, dict):
            raise ValueError("reviewed plan and token budget must both be present")
        replay = token_budget.measure(rendered.decode(), model_spec=recorded.get("model_spec"))
        if not replay["passed"] or json.dumps(replay, sort_keys=True) != json.dumps(
            recorded, sort_keys=True
        ):
            raise ValueError("token measurement does not match the reviewed plan")
    inventory = _inventory(root)
    if inventory != {name: entry["sha256"] for name, entry in plan["retained"].items()}:
        raise ValueError("invalid composition inventory")
    content = {}
    for name, digest in inventory.items():
        data = (root / name).read_bytes()
        if sha256_bytes(data) != digest:
            raise ValueError("composed asset changed")
        content[name] = data
    snapshot.add_current_content(content)


def add_compose_parser(commands) -> None:
    parser = commands.add_parser(
        "experience-compose", help="prepare candidate context for a new run"
    )
    parser.add_argument("--campaigns", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-context-bytes", type=int, required=True)
    parser.add_argument("--fit-budget", action="store_true")
    group = parser.add_argument_group("optional local token limit (supply all six arguments)")
    group.add_argument("--tokenizer-json", type=Path, help="path to the offline tokenizer")
    group.add_argument("--tokenizer-sha256", help="independently trusted tokenizer SHA-256")
    group.add_argument("--tokenizer-id")
    group.add_argument("--model-spec", help="exact parent model specification")
    group.add_argument("--max-tokens", type=int, help="full model context window")
    group.add_argument("--reserved-tokens", type=int, help="reserve for task, template and output")
    for option in ("select", "protect", "prefer", "exclude"):
        parser.add_argument(
            "--" + option,
            action="append",
            default=[],
            metavar="VERSION:PATH" if option == "select" else "PATH",
        )


def run_compose(args: argparse.Namespace) -> int:
    try:
        options = {k: v for k, v in vars(args).items() if k != "command"}
        fields = (
            "tokenizer_json",
            "tokenizer_sha256",
            "tokenizer_id",
            "model_spec",
            "max_tokens",
            "reserved_tokens",
        )
        config = {k: options.pop(k, None) for k in fields}
        if any(v is not None for v in config.values()):
            if any(v is None for v in config.values()):
                raise ValueError("supply all six local token budget arguments")
            options["token_budget"] = TokenBudget.from_file(
                config.pop("tokenizer_json"),
                expected_sha256=config.pop("tokenizer_sha256"),
                **config,
            )
        result = compose_experience(**options)
        count = ""
        if "token_budget" in result:
            count = f"context_tokens={result['token_budget']['context_tokens']} "
        digest = sha256_bytes((args.output / "plan.json").read_bytes())
        print(
            f"retained={len(result['retained'])} omitted={len(result['omitted'])} "
            f"context_bytes={result['context_bytes']} {count}plan_sha256={digest}"
        )
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"experience-compose rejected: {exc}", file=sys.stderr)
        return 3
