"""Compare two verified generations, or replay a pinned independent first-run study."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from statistics import mean

from .comparison import read_json
from .evidence import load_evidence_snapshot
from .experience_review import _PROVENANCE, _campaign_chain
from .identity import sha256_bytes, tree_digest
from .paired import compare_rows
from .replication import analyze_replicates
from .series_trends import _summarize_chain, _write_reports, analyze_series_trends

_DIGEST = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_INPUTS = ("r0_instructions_sha256", "context_sha256", "tree_sha256")
_SUMMARY = (
    "index",
    "version",
    "state_sha256",
    *_INPUTS,
    "r0_mean",
    "r1_mean",
    "mean_delta",
    "context_bytes",
    "asset_count",
)


def _valid_string(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _provenance(report: dict) -> dict:
    if not isinstance(report, dict):
        raise TypeError("expected a verified series object")
    values = report.get("provenance")
    for field in _PROVENANCE:
        if not isinstance(values, dict) or not _valid_string(values.get(field)):
            raise ValueError(f"missing provenance: {field}")
    if not _DIGEST.fullmatch(values["run_config_sha256"]) or values["model_spec"] == "task-bound":
        raise ValueError("missing explicit model or run_config_sha256")
    return {field: values[field] for field in _PROVENANCE}


def _claim_sessions(generations: list, seen: set) -> None:
    for generation in generations:
        if not isinstance(generation, dict):
            raise TypeError("expected generation records")
        for field in ("r0_session_id", "r1_session_id"):
            session = generation.get(field)
            if not _valid_string(session) or session.strip() in seen:
                raise ValueError("experiments contain a missing or reused session")
            seen.add(session.strip())


def _select(report: dict, index: int | None, sessions: set) -> tuple[dict, dict]:
    generations = report.get("generations")
    if (
        type(report.get("schema_version")) is not int
        or report["schema_version"] != 1
        or report.get("analysis") != "sequential_descriptive"
        or report.get("independent_replicates") is not False
        or not isinstance(generations, list)
        or not 2 <= len(generations) <= 100
        or type(report.get("n_generations")) is not int
        or report["n_generations"] != len(generations)
    ):
        raise ValueError("expected a verified series-trends result")
    _claim_sessions(generations, sessions)
    if index is None:
        index = len(generations)
    if type(index) is not int or not 1 <= index <= len(generations):
        raise ValueError("generation index must be one-based and within this series")
    g = generations[index - 1]
    if (
        type(g.get("index")) is not int
        or g["index"] != index
        or not _valid_string(g.get("version"))
        or any(type(g.get(k)) is not int or g[k] <= 0 for k in ("context_bytes", "asset_count"))
        or any(
            not isinstance(g.get(k), str) or not _DIGEST.fullmatch(g[k])
            for k in (*_INPUTS, "state_sha256")
        )
        or not isinstance(g.get("items"), list)
        or type(report.get("n_pairs")) is not int
        or len(g["items"]) != report["n_pairs"]
    ):
        raise ValueError("invalid selected generation or item count")
    indexed = {}
    for row in g["items"]:
        if (
            not isinstance(row, dict)
            or not _valid_string(row.get("item_id"))
            or row["item_id"] in indexed
            or type(row.get("critical")) is not bool
            or any(
                type(row.get(k)) not in (float, int) or not 0 <= row[k] <= 1 for k in ("r0", "r1")
            )
        ):
            raise ValueError("invalid or duplicate score row")
        indexed[row["item_id"]] = row
    replay = compare_rows(_scores(indexed, "r1"), _scores(indexed, "r0"))
    for key, value in (
        ("r0_mean", replay.mean_without),
        ("r1_mean", replay.mean_with),
        ("mean_delta", replay.mean_delta),
    ):
        if type(g.get(key)) not in (float, int) or g[key] != value:
            raise ValueError(f"generation summary does not reproduce: {key}")
    return {key: g[key] for key in _SUMMARY}, indexed


def _scores(indexed: dict, arm: str) -> list[dict]:
    return [
        {"item_id": key, "score": row[arm], "critical": row["critical"]}
        for key, row in indexed.items()
    ]


def compare_experiments(
    left: dict, right: dict, *, left_index: int | None = None, right_index: int | None = None
) -> dict:
    """Describe right minus left at selected generations of two verified series."""
    provenance = _provenance(left)
    other = _provenance(right)
    for key, value in provenance.items():
        if value != other[key]:
            raise ValueError(f"experiments differ in {key}")
    sessions = set()
    a, before = _select(left, left_index, sessions)
    b, after = _select(right, right_index, sessions)
    if a["r0_instructions_sha256"] != b["r0_instructions_sha256"]:
        raise ValueError("experiments use different R0 instructions")
    # compare_rows joins on item identity and propagates critical flags from either side.
    paired = compare_rows(_scores(after, "r1"), _scores(before, "r1"))
    items = []
    for row in paired.per_item:
        key = row["item_id"]
        items.append(
            {
                "item_id": key,
                "critical": row["critical"],
                "left": row["without"],
                "right": row["with"],
                "delta": row["delta"],
                "left_r0": before[key]["r0"],
                "right_r0": after[key]["r0"],
            }
        )
    return {
        "schema_version": 1,
        "analysis": "cross_experiment_descriptive",
        "direction": "right-left",
        "independent_replicates": False,
        "provenance": provenance,
        "left": a,
        "right": b,
        "n_pairs": paired.n_pairs,
        "mean_delta": paired.mean_delta,
        "baseline_delta": mean(row["right_r0"] - row["left_r0"] for row in items),
        "gain_delta": b["mean_delta"] - a["mean_delta"],
        "context_delta_bytes": b["context_bytes"] - a["context_bytes"],
        "asset_delta": b["asset_count"] - a["asset_count"],
        "improved": paired.improved,
        "unchanged": paired.unchanged,
        "regressed": paired.regressed,
        "critical_regressions": paired.critical_regressions,
        "items": items,
    }


def _protocol(raw: bytes, expected: str) -> dict:
    if sha256_bytes(raw) != expected:
        raise ValueError("replication protocol digest mismatch")
    spec = read_json(raw)
    names, items = spec.get("series_ids"), spec.get("items")
    if (
        set(spec)
        != {
            "schema_version",
            "design",
            "protocol_id",
            "series_ids",
            "provenance",
            "items",
            *_INPUTS,
        }
        or type(spec["schema_version"]) is not int
        or spec["schema_version"] != 1
        or spec["design"] != "independent_real_runs"
        or not isinstance(spec["protocol_id"], str)
        or not _ID.fullmatch(spec["protocol_id"])
        or not isinstance(names, list)
        or not 2 <= len(names) <= 100
        or any(not isinstance(x, str) or not _ID.fullmatch(x) for x in names)
        or len({x.casefold() for x in names}) != len(names)
        or not isinstance(items, dict)
        or not items
        or any(not key.strip() or type(flag) is not bool for key, flag in items.items())
        or any(
            not isinstance(spec[key], str) or not _DIGEST.fullmatch(spec[key]) for key in _INPUTS
        )
        or _provenance(spec) != spec["provenance"]
    ):
        raise ValueError("invalid independent study protocol")
    source = spec["provenance"]
    for field in ("model_spec", "task_revision", "scorer_revision"):
        if re.search(
            r"(^|[^a-z0-9])(synthetic|mock(?:llm)?|offline|fixture|stub|dummy)([^a-z0-9]|$)",
            source[field].casefold(),
        ):
            raise ValueError("mock or synthetic inputs cannot establish independent replication")
    return spec


def _series_root(path: Path) -> Path:
    if path.is_symlink() or not path.is_dir():
        raise ValueError("expected a real series directory")
    return path.resolve()


def replicate_experiments(
    series: Sequence[Path], *, protocol: bytes, expected_protocol_sha256: str
) -> dict:
    """Take the prespecified first generation only, without reading later results."""
    spec = _protocol(protocol, expected_protocol_sha256)
    roots = {root.name: root for root in (_series_root(Path(path)) for path in series)}
    if len(roots) != len(series) or set(roots) != set(spec["series_ids"]):
        raise ValueError("supply every declared series exactly once")
    sessions, evidence, records = set(), set(), []
    for name in spec["series_ids"]:
        root = roots[name] / "generation-001"
        entries, states = _campaign_chain([root])
        report = _summarize_chain(entries, states, allow_first=True)
        g = report["generations"][0]
        _claim_sessions([g], sessions)
        if (
            report["provenance"] != spec["provenance"]
            or any(g[key] != spec[key] for key in _INPUTS)
            or {row["item_id"]: row["critical"] for row in g["items"]} != spec["items"]
        ):
            raise ValueError(f"series does not match preregistered inputs: {name}")
        manifest, _, digest = load_evidence_snapshot(root / "evidence", require_gold_excluded=True)
        if (
            digest != g["evidence_tree_sha256"]
            or digest in evidence
            or manifest["source_run_id"] != g["r0_session_id"]
            or manifest["task_revision"] != report["provenance"]["task_revision"]
        ):
            raise ValueError("reused or inconsistent campaign evidence")
        evidence.add(digest)
        records.append(
            {
                "campaign_id": name,
                "n_pairs": report["n_pairs"],
                "mean_delta": g["mean_delta"],
                "state_sha256": g["state_sha256"],
                "evidence_tree_sha256": digest,
            }
        )
    summary = analyze_replicates(records).as_dict()
    summary["campaign_deltas"] = list(summary["campaign_deltas"])
    return {
        "schema_version": 1,
        "analysis": "declared_independent_campaigns",
        "protocol_id": spec["protocol_id"],
        "protocol_sha256": expected_protocol_sha256,
        "provenance": spec["provenance"],
        "generation_index": 1,
        "n_pairs": len(spec["items"]),
        "campaigns": records,
        **{k: spec[k] for k in _INPUTS},
        "replication": summary,
    }


def load_experiment_series(path: Path) -> dict:
    """Replay a complete series for descriptive comparison, including legacy evidence."""
    base = _series_root(path)
    roots = sorted(base.glob("generation-[0-9][0-9][0-9]"))
    if any(p.name != f"generation-{n:03d}" for n, p in enumerate(roots, 1)):
        raise ValueError("numbered generations must start at 001 and have no gaps")
    state = base / "series-state.json"
    if state.is_symlink():
        raise ValueError("unsafe series state")
    if state.exists():
        if not state.is_file():
            raise ValueError("invalid series state")
        rows = read_json(state.read_bytes()).get("generations")
        if (
            not isinstance(rows, list)
            or len(rows) != len(roots)
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise ValueError("inconsistent series record")
        if any("historical_gate" in row for row in rows):
            return analyze_series_trends(roots, series_state=state)
    # Legacy series without recorded historical verdicts expose scores only.
    report = analyze_series_trends(roots)
    for root, entry in zip(roots, report["generations"], strict=True):
        if tree_digest(root / "evidence") != entry["evidence_tree_sha256"]:
            raise ValueError("campaign evidence tree changed")
    return report


def add_experiment_parser(commands):
    compare = commands.add_parser("experiment-compare", help="compare two series descriptively")
    for side in ("left", "right"):
        compare.add_argument("--" + side, type=Path, required=True, metavar="SERIES")
        compare.add_argument("--" + side + "-index", type=int, metavar="N")
    repeat = commands.add_parser("experiment-replicate", help="replay predeclared independent runs")
    repeat.add_argument("--series", type=Path, nargs="+", required=True)
    repeat.add_argument("--protocol", type=Path, required=True)
    repeat.add_argument("--expected-protocol-sha256", required=True)
    for parser in (compare, repeat):
        parser.add_argument("--output", type=Path, required=True)


def run_experiment(args: argparse.Namespace) -> int:
    try:
        if args.command == "experiment-compare":
            roots = [args.left, args.right]
            result = compare_experiments(
                load_experiment_series(args.left),
                load_experiment_series(args.right),
                left_index=args.left_index,
                right_index=args.right_index,
            )
        elif args.command == "experiment-replicate":
            roots = args.series
            if (
                args.protocol.is_symlink()
                or not args.protocol.is_file()
                or any(args.protocol.resolve().is_relative_to(path.resolve()) for path in roots)
            ):
                raise ValueError("provide a separate protocol outside all input series")
            result = replicate_experiments(
                roots,
                protocol=args.protocol.read_bytes(),
                expected_protocol_sha256=args.expected_protocol_sha256,
            )
        else:
            raise ValueError("unknown experiment command")
        _write_reports(
            [
                (
                    args.output,
                    json.dumps(
                        result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
                    )
                    + "\n",
                )
            ],
            roots,
        )
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 3
    print(f"{result['analysis']} n_pairs={result['n_pairs']}")
    return 0
