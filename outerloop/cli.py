from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .gates import GatePolicy, evaluate_gate
from .inspect_ai import read_inspect_samples
from .paired import compare_rows, compare_slices
from .replication import analyze_replicates, evaluate_replication_gate


def _read_rows(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read score rows from {path}") from exc
    if not isinstance(rows, list):
        raise TypeError(f"score file must contain a JSON list: {path}")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(prog="outerloop")
    commands = parser.add_subparsers(dest="command", required=True)

    inspect_log = commands.add_parser("inspect-log", help="export original Inspect sample scores")
    inspect_log.add_argument("log_path", type=Path)
    inspect_log.add_argument("--output", type=Path, required=True)

    compare = commands.add_parser("compare", help="pair R1/R0 scores and evaluate release gate")
    compare.add_argument("--r1", type=Path, required=True, help="R1 Inspect score export JSON")
    compare.add_argument("--r0", type=Path, required=True, help="R0 Inspect score export JSON")
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--min-pairs", type=int, default=30)
    compare.add_argument("--min-mean-delta", type=float, default=0.0)
    compare.add_argument("--min-r1-mean", type=float, default=None)
    compare.add_argument("--max-regression-fraction", type=float, default=0.10)
    compare.add_argument("--max-p-value", type=float, default=0.05)
    compare.add_argument("--slice-field", default=None)
    compare.add_argument("--min-slice-mean-delta", type=float, default=None)
    compare.add_argument("--max-slice-regression-fraction", type=float, default=None)
    compare.add_argument("--safety-passed", action="store_true")
    compare.add_argument("--approval-record", default="")
    compare.add_argument("--campaign-id", default=None, help="stable unique ID for later independent replication")

    replicate = commands.add_parser(
        "replicate",
        help="aggregate independent paired campaign reports",
    )
    replicate.add_argument("--reports", nargs="+", type=Path, required=True)
    replicate.add_argument("--output", type=Path, required=True)
    replicate.add_argument("--min-campaigns", type=int, default=3)
    replicate.add_argument("--min-mean-delta", type=float, default=0.0)
    replicate.add_argument("--min-ci-lower", type=float, default=0.0)
    replicate.add_argument("--max-negative-campaign-fraction", type=float, default=0.0)
    replicate.add_argument("--max-p-value", type=float, default=0.05)
    replicate.add_argument("--safety-passed", action="store_true")
    replicate.add_argument("--approval-record", default="")

    args = parser.parse_args()

    if args.command == "inspect-log":
        rows = read_inspect_samples(args.log_path)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"exported {len(rows)} original Inspect sample scores to {args.output}")
        return 0

    if args.command == "replicate":
        campaign_reports = []
        for path in args.reports:
            payload = json.loads(path.read_text(encoding="utf-8"))
            paired = payload.get("paired_report", payload)
            if "campaign_id" not in paired and payload.get("campaign_id"):
                paired = dict(paired, campaign_id=payload["campaign_id"])
            campaign_reports.append(paired)
        report = analyze_replicates(campaign_reports)
        gate = evaluate_replication_gate(
            report,
            min_campaigns=args.min_campaigns,
            min_mean_delta=args.min_mean_delta,
            min_ci_lower=args.min_ci_lower,
            max_negative_campaign_fraction=args.max_negative_campaign_fraction,
            max_p_value=args.max_p_value,
            safety_passed=args.safety_passed,
            human_approved=bool(args.approval_record.strip()),
        )
        payload = {
            "schema_version": 1,
            "campaign_report_files": [str(path) for path in args.reports],
            "replication_report": report.as_dict(),
            "gate": gate,
            "safety_evidence_supplied": args.safety_passed,
            "approval_record": args.approval_record.strip() or None,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"campaigns={report.n_campaigns} "
            f"mean_campaign_delta={report.mean_campaign_delta:.6f} "
            f"ci_lower={report.ci_lower:.6f} p_value={report.p_value:.6f} "
            f"gate_passed={gate['passed']}"
        )
        return 0 if gate["passed"] else 3

    if args.command == "compare":
        report = compare_rows(_read_rows(args.r1), _read_rows(args.r0))
        slice_reports = (
            compare_slices(
                _read_rows(args.r1),
                _read_rows(args.r0),
                slice_field=args.slice_field,
            )
            if args.slice_field
            else None
        )
        policy = GatePolicy(
            min_pairs=args.min_pairs,
            min_mean_delta=args.min_mean_delta,
            min_r1_mean=args.min_r1_mean,
            max_regression_fraction=args.max_regression_fraction,
            max_p_value=args.max_p_value,
            min_slice_mean_delta=args.min_slice_mean_delta,
            max_slice_regression_fraction=args.max_slice_regression_fraction,
        )
        gate = evaluate_gate(
            report,
            policy,
            safety_passed=args.safety_passed,
            human_approved=bool(args.approval_record.strip()),
            slice_reports=slice_reports,
        )
        payload = {
            "schema_version": 1,
            "r1_file": str(args.r1),
            "r0_file": str(args.r0),
            "campaign_id": args.campaign_id,
            "paired_report": asdict(report) | (
                {"campaign_id": args.campaign_id} if args.campaign_id else {}
            ),
            "slice_reports": (
                {label: asdict(value) for label, value in slice_reports.items()}
                if slice_reports is not None else None
            ),
            "gate": asdict(gate),
            "safety_evidence_supplied": args.safety_passed,
            "approval_record": args.approval_record.strip() or None,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"pairs={report.n_pairs} mean_delta={report.mean_delta:.6f} "
            f"ci_lower={gate.ci_lower} p_value={gate.p_value} gate_passed={gate.passed}"
        )
        return 0 if gate.passed else 3

    return 2
