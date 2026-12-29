"""Descriptive changes along one verified chain of dependent generations."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from statistics import mean

from .comparison import read_json
from .experience_review import _PROVENANCE, _campaign_chain, _validated_rows
from .identity import sha256_bytes, tree_digest


def _verify_sources(state: dict) -> None:
    evidence = state.get("evidence_receipt")
    if (
        not isinstance(evidence, dict)
        or evidence.get("gold_excluded") is not True
        or evidence.get("tree_sha256") != state["collection"].get("evidence_tree_sha256")
    ):
        raise ValueError("missing or inconsistent evidence receipt")
    for value in (
        evidence.get("tree_sha256"),
        state["r0"].get("instructions_sha256"),
        state["r1"].get("run_config_sha256"),
    ):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("missing or malformed evidence, baseline or configuration digest")


def _preflight_summary(entry: dict, state: dict) -> dict:
    """Expose only bound, passing receipts. Legacy runs may lack these checks."""
    result = {}
    frozen = state["frozen"]
    fields = ("lesson_review", "token_budget")
    if not any(field in frozen for field in fields):
        return result
    if frozen.get("context_sha256") != entry["context_sha256"]:
        raise ValueError("preflight instruction digest mismatch")
    if "lesson_review" in frozen:
        review = frozen["lesson_review"]
        if (
            not isinstance(review, dict)
            or review.get("passed") is not True
            or review.get("tree_sha256") != entry["tree_sha256"]
            or review.get("decision") != "no_listed_conflict"
            or review.get("findings") != []
            or not isinstance(review.get("matched_rule_ids"), list)
            or not re.fullmatch(r"[a-f0-9]{64}", review.get("policy_sha256", ""))
        ):
            raise ValueError("inconsistent lesson review")
        result.update(
            lesson_rules=len(review["matched_rule_ids"]),
            lesson_policy_sha256=review["policy_sha256"],
        )
    if "token_budget" in frozen:
        receipt = frozen["token_budget"]
        if (
            not isinstance(receipt, dict)
            or receipt.get("passed") is not True
            or receipt.get("model_spec") != state["r1"]["model_spec"]
            or receipt.get("context_sha256") != entry["context_sha256"]
            or any(
                type(receipt.get(n)) is not int or receipt[n] < 1
                for n in ("context_tokens", "max_tokens", "reserved_tokens")
            )
            or type(receipt.get("remaining_tokens")) is not int
            or receipt["remaining_tokens"] < 0
            or receipt["remaining_tokens"] + receipt["context_tokens"] + receipt["reserved_tokens"]
            != receipt["max_tokens"]
        ):
            raise ValueError("inconsistent token budget")
        result.update(
            context_tokens=receipt["context_tokens"], remaining_tokens=receipt["remaining_tokens"]
        )
    return result


def _change_summary(items: list[dict], reference: str) -> dict:
    field = f"delta_vs_{reference}"
    if items[0][field] is None:
        change = regressed = critical = None
    else:
        change = mean(item[field] for item in items)
        declines = [item for item in items if item[field] < 0]
        regressed = len(declines)
        critical = sum(item["critical"] for item in declines)
    return {
        field: change,
        f"regressed_vs_{reference}": regressed,
        f"critical_regressions_vs_{reference}": critical,
    }


def analyze_series_trends(
    campaigns: Sequence[str | Path], *, series_state: Path | None = None
) -> dict:
    """Replay aligned scores, using only the prefix through each generation for its history."""
    generations, states = _campaign_chain(campaigns)
    report = _summarize_chain(generations, states)
    if series_state is not None:
        if series_state.is_symlink() or not series_state.is_file():
            raise ValueError("expected a regular series state file")
        _attach_decisions(report, states, series_state.read_bytes())
        for root, entry in zip(campaigns, report["generations"], strict=True):
            if tree_digest(Path(root) / "evidence") != entry["evidence_tree_sha256"]:
                raise ValueError("campaign evidence tree changed")
    return report


def _summarize_chain(generations: list[dict], states: list[dict], *, allow_first=False) -> dict:
    _validated_rows(states, allow_first=allow_first)
    best: dict[str, tuple[float, str]] = {}
    first, previous, critical_ids = {}, {}, set()
    results = []
    for index, (entry, state) in enumerate(zip(generations, states, strict=True), start=1):
        _verify_sources(state)
        paired = state["paired_report"]
        items = []
        for row in paired["per_item"]:
            key, score = row["item_id"], row["with"]
            if row["critical"]:
                critical_ids.add(key)
            first.setdefault(key, score)
            if key not in best or score > best[key][0]:
                best[key] = (score, entry["version"])
            items.append(
                {
                    "item_id": key,
                    "critical": key in critical_ids,
                    "critical_in_generation": row["critical"],
                    "r0": row["without"],
                    "r1": score,
                    "delta": row["delta"],
                    "delta_vs_parent": score - previous[key] if index > 1 else None,
                    "delta_vs_first": score - first[key],
                    "best_score": best[key][0],
                    "best_version": best[key][1],
                    "delta_vs_best": score - best[key][0],
                }
            )
            previous[key] = score

        results.append(
            {
                "index": index,
                "version": entry["version"],
                "parent_version": entry["parent_version"],
                "state_sha256": entry["state_sha256"],
                "tree_sha256": entry["tree_sha256"],
                "context_sha256": entry["context_sha256"],
                "evidence_tree_sha256": state["evidence_receipt"]["tree_sha256"],
                "r0_session_id": state["r0"]["session_id"],
                "r1_session_id": state["r1"]["session_id"],
                "r0_instructions_sha256": state["r0"]["instructions_sha256"],
                "baseline_changed": (
                    state["r0"]["instructions_sha256"] != results[-1]["r0_instructions_sha256"]
                    if results
                    else None
                ),
                "asset_count": len(entry["assets"]),
                "context_bytes": entry["context_bytes"],
                **_preflight_summary(entry, state),
                "context_delta_bytes": (
                    entry["context_bytes"] - results[-1]["context_bytes"] if results else None
                ),
                "r0_mean": paired["mean_without"],
                "r1_mean": paired["mean_with"],
                "mean_delta": paired["mean_delta"],
                "regressed": paired["regressed"],
                "critical_regressions": paired["critical_regressions"],
                **_change_summary(items, "parent"),
                **_change_summary(items, "first"),
                **_change_summary(items, "best"),
                "items": items,
            }
        )
    return {
        "schema_version": 1,
        "analysis": "sequential_descriptive",
        "independent_replicates": False,
        "n_generations": len(results),
        "n_pairs": len(first),
        "provenance": {field: states[0]["r1"][field] for field in _PROVENANCE},
        "generations": results,
    }


def _retention_result(latest: dict, limit: float) -> dict:
    """Use one historical rule during evolution and when replaying a retained decision."""
    fraction = latest["regressed_vs_best"] / len(latest["items"])
    reasons = []
    if latest["critical_regressions_vs_best"]:
        reasons.append("historical_critical_regression")
    if fraction > limit:
        reasons.append("historical_regression_fraction_exceeded")
    return {
        "passed": not reasons,
        "reasons": reasons,
        "prior_generations": latest["index"] - 1,
        "state_sha256": latest["state_sha256"],
        "tree_sha256": latest["tree_sha256"],
        "evidence_tree_sha256": latest["evidence_tree_sha256"],
        "n_pairs": len(latest["items"]),
        "max_historical_regression_fraction": limit,
        "regression_fraction": fraction,
        "regressed": latest["regressed_vs_best"],
        "critical_regressions": latest["critical_regressions_vs_best"],
        "declines": [
            {
                key: item[key]
                for key in (
                    "item_id",
                    "critical",
                    "best_version",
                    "best_score",
                    "r1",
                    "delta_vs_best",
                )
            }
            for item in latest["items"]
            if item["delta_vs_best"] < 0
        ],
    }


def _same(left, right) -> bool:
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def _attach_decisions(report: dict, states: list[dict], raw: bytes) -> None:
    """Bind the complete optional series record without serializing approval text or paths."""
    state = read_json(raw)
    rows = state.get("generations")
    if not isinstance(rows, list) or len(rows) != report["n_generations"]:
        raise ValueError("supply the entire series, in order")
    active = report["generations"][0]["parent_version"]
    limit = None
    reason = "max_generations_reached"
    for row, g, campaign in zip(rows, report["generations"], states, strict=True):
        if not isinstance(row, dict):
            raise TypeError("invalid series record")
        idx, version = g["index"], g["version"]
        gate, history = row.get("gate"), row.get("historical_gate")
        if (
            not isinstance(gate, dict)
            or type(gate.get("passed")) is not bool
            or not isinstance(history, dict)
            or not _same(row.get("generation"), idx)
            or row.get("candidate_version") != version
            or row.get("parent_version") != active
            or row.get("campaign_status") != "completed"
            or not _same(row.get("paired_report"), campaign["paired_report"])
        ):
            raise ValueError("series record does not match the completed campaigns")
        if idx == 1:
            limit = history.get("max_historical_regression_fraction")
            if type(limit) not in (int, float) or not 0 <= limit <= 1:
                raise ValueError("missing or invalid historical limit")
        expected = _retention_result(g, limit)
        if not _same(history, expected):
            raise ValueError("historical decision does not reproduce")

        status = row.get("status")
        if not gate["passed"] or not expected["passed"]:
            expected_status = "rejected"
            failure = "release" if not gate["passed"] else "historical"
            reason = f"generation_{idx}_{failure}_gate_rejected"
        elif "activation" not in row:
            expected_status = "awaiting_human_approval"
            reason = f"generation_{idx}_human_approval_missing"
        else:
            activation = row["activation"]
            if (
                not isinstance(activation, dict)
                or activation.get("action") != "activate"
                or activation.get("version") != version
                or activation.get("tree_sha256") != g["tree_sha256"]
                or not isinstance(activation.get("approval"), str)
                or not activation["approval"].strip()
            ):
                raise ValueError("inconsistent activation record")
            expected_status = "promoted"
            active = version
        if status != expected_status or (
            status != "promoted" and (idx != len(rows) or "activation" in row)
        ):
            raise ValueError("inconsistent series decision")
        g["decision"] = {
            "status": status,
            "release_gate_passed": gate["passed"],
            "historical_reasons": expected["reasons"],
            "max_historical_regression_fraction": limit,
            "active_after": active,
        }
    if (
        state.get("active_version") != active
        or state.get("stopped_reason") != reason
        or state.get("status")
        != ("completed" if reason == "max_generations_reached" else "stopped")
    ):
        raise ValueError("inconsistent final series status")
    report["series"] = {"active_version": active, "state_sha256": sha256_bytes(raw)}


def add_series_trends_parser(commands) -> argparse.ArgumentParser:
    parser = commands.add_parser("series-trends", help="compare dependent generations in order")
    parser.add_argument("--campaigns", nargs="+", type=Path, required=True, help="oldest first")
    parser.add_argument("--output", type=Path, required=True, help="new JSON report")
    parser.add_argument(
        "--series-state", type=Path, help="bind a full series with historical protection enabled"
    )
    return parser


def _write_reports(outputs: list[tuple[Path, str]], campaigns: list[Path]) -> None:
    roots = [root.resolve() for root in campaigns]
    paths = [dest.resolve() for dest, _ in outputs]
    if any(path.is_relative_to(root) for path in paths for root in roots):
        raise ValueError("write reports outside the input campaigns")
    if any(
        path.is_relative_to(other)
        for i, path in enumerate(paths)
        for j, other in enumerate(paths)
        if i != j
    ):
        raise ValueError("output paths must be distinct and cannot be nested")
    if any(path.exists() or path.is_symlink() for path, _ in outputs):
        raise FileExistsError("refusing to overwrite a prior report")
    created = []
    try:
        for dest, text in outputs:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("x", encoding="utf-8", newline="\n") as out:
                created.append(dest)
                out.write(text)
    except (OSError, UnicodeError):
        for dest in created:
            dest.unlink(missing_ok=True)
        raise


def run_series_trends(
    args: argparse.Namespace, *, render_html: Callable[[dict], str] | None = None
) -> int:
    try:
        report = analyze_series_trends(
            args.campaigns, series_state=getattr(args, "series_state", None)
        )
        text = json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
        outputs = [(args.output, text + "\n")]
        if getattr(args, "html", None) is not None:
            if render_html is None:
                raise ValueError("no HTML renderer was supplied")
            outputs.append((args.html, render_html(report)))
        _write_reports(outputs, args.campaigns)
    except (OSError, TypeError, ValueError, OverflowError) as exc:
        print(f"series-trends: {exc}", file=sys.stderr)
        return 3
    print(f"sequential_descriptive generations={report['n_generations']} pairs={report['n_pairs']}")
    return 0
