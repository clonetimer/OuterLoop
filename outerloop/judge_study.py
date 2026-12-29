"""Offline comparison of judge models on one fixed, stratified anchor panel."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

from .identity import sha256_bytes
from .judge_agreement import _score, analyze_judge_agreement
from .paired import bootstrap_mean_delta_ci, compare_rows


def _label(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _validate_study(source: dict) -> tuple[str, dict, dict, dict]:
    fields = {"schema_version", "data_kind", "gold_scores", "anchor_groups", "runs"}
    if not isinstance(source, dict) or set(source) != fields:
        raise ValueError(f"expected exactly the study fields {sorted(fields)}")
    if type(source["schema_version"]) is not int or source["schema_version"] != 1:
        raise ValueError("unsupported judge study schema_version")
    if source["data_kind"] not in ("synthetic", "recorded"):
        raise ValueError("data_kind must be synthetic or recorded")

    gold, labels = source["gold_scores"], source["anchor_groups"]
    if not isinstance(gold, dict) or not gold or not all(map(_label, gold)):
        raise ValueError("gold_scores requires non-empty anchor IDs")
    if not isinstance(labels, dict) or labels.keys() != gold.keys():
        raise ValueError("anchor_groups must cover the exact gold anchor set")
    groups = defaultdict(list)
    for anchor in sorted(gold):
        _score(gold[anchor], f"gold score {anchor}")
        if not _label(labels[anchor]):
            raise ValueError(f"invalid group for {anchor}")
        groups[labels[anchor]].append(anchor)
    for label, ids in groups.items():
        if len(ids) < 3:
            raise ValueError(f"group {label} requires at least 3 anchors")

    runs = source["runs"]
    if not isinstance(runs, dict) or len(runs) < 3 or not all(map(_label, runs)):
        raise ValueError("runs requires at least 3 distinct judge model IDs")
    scores = {}
    protocols = set()
    for model, run in runs.items():
        if not isinstance(run, dict) or set(run) != {"protocol_sha256", "anchor_scores"}:
            raise ValueError(f"invalid run fields for {model}")
        digest = run["protocol_sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"invalid protocol_sha256 for {model}")
        protocols.add(digest)
        values = run["anchor_scores"]
        if not isinstance(values, dict) or values.keys() != gold.keys():
            raise ValueError(f"{model} must score the exact gold anchor set")
        scores[model] = values
    if len(protocols) != 1:
        raise ValueError("judge runs must declare the same protocol_sha256")
    return protocols.pop(), scores, gold, groups


def _summarize(
    panel: dict, gold: dict, *, bootstrap_resamples: int, confidence: float, seed: int
) -> dict:
    agreement = analyze_judge_agreement(
        panel, bootstrap_resamples=bootstrap_resamples, confidence=confidence, seed=seed
    )
    by_model, absolute_errors = {}, {}
    for model in agreement["judge_ids"]:
        errors = {a: panel[model][a] - gold[a] for a in agreement["anchor_ids"]}
        by_model[model] = {
            "mean_bias_vs_gold": mean(errors.values()),
            "mae": mean(map(abs, errors.values())),
            "rmse": math.sqrt(mean(e * e for e in errors.values())),
            "error_by_anchor": errors,
        }
        absolute_errors[model] = [
            {"item_id": a, "score": abs(error)} for a, error in errors.items()
        ]
    # A and B must use the SAME resampled anchors in each paired contrast.
    for pair in agreement["pairwise"]:
        a, b = pair["judge_a"], pair["judge_b"]
        report = compare_rows(absolute_errors[a], absolute_errors[b])
        pair["gold_mae_delta_a_minus_b"] = report.mean_delta
        pair["gold_mae_delta_interval"] = (
            list(
                bootstrap_mean_delta_ci(
                    report, resamples=bootstrap_resamples, confidence=confidence, seed=seed
                )
            )
            if bootstrap_resamples
            else None
        )
    return {"agreement": agreement, "vs_gold": by_model}


def analyze_judge_study(
    source: dict, *, bootstrap_resamples: int = 0, confidence: float = 0.95, seed: int = 0
) -> dict:
    """Report agreement, signed errors, and paired MAE contrasts pooled and by group."""
    protocol, panel, gold, groups = _validate_study(source)
    options = {"bootstrap_resamples": bootstrap_resamples, "confidence": confidence, "seed": seed}
    overall = _summarize(panel, gold, **options)
    by_group = {}
    for label, anchors in sorted(groups.items()):
        subset = {m: {a: scores[a] for a in anchors} for m, scores in panel.items()}
        by_group[label] = _summarize(subset, gold, **options)
    return {
        "schema_version": 1,
        "data_kind": source["data_kind"],
        "protocol_sha256": protocol,
        "overall": overall,
        "by_group": by_group,
        "interpretation": (
            "Descriptive judge errors on supplied anchors only. Protocol and source "
            "labels are caller declarations. Intervals are marginal. No release decision."
        ),
    }


def add_judge_study_parser(commands) -> None:
    parser = commands.add_parser("judge-study", help="compare judge models by anchor group")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-resamples", type=int, default=0)
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--seed", type=int, default=0)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def run_judge_study(args: argparse.Namespace) -> int:
    try:
        raw = args.input.read_bytes()
        source = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)
        report = analyze_judge_study(
            source,
            bootstrap_resamples=args.bootstrap_resamples,
            confidence=args.confidence,
            seed=args.seed,
        )
        report["input_sha256"] = sha256_bytes(raw)
        text = json.dumps(report, sort_keys=True, indent=2, allow_nan=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8", newline="\n") as output:
            output.write(text + "\n")
    except (OSError, TypeError, ValueError) as exc:
        print(f"judge-study: {exc}", file=sys.stderr)
        return 3
    print(f"data_kind={report['data_kind']} groups={len(report['by_group'])}")
    return 0
