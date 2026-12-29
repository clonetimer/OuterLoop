from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from .audit_bundle import (
    audit_manifest,
    audit_manifest_digest,
    verify_audit_manifest,
)
from .comparison import comparison_report
from .evidence_review import evidence_manifest, verify_claim_evidence
from .experience_compose import add_compose_parser, run_compose
from .experience_review import add_experience_review_parser, run_experience_review
from .experiment_compare import add_experiment_parser, run_experiment
from .gates import GatePolicy
from .inspect_ai import read_inspect_samples
from .judge_drift import judge_drift
from .judge_study import add_judge_study_parser, run_judge_study
from .judges import aggregate_judges, calibrate_judges
from .key_rotation import add_rotation_parsers, run_rotation
from .lesson_review import add_lesson_parser, run_lesson_review
from .provider_preflight import add_provider_parser, run_provider_preflight
from .release_evidence import add_release_parsers, run_release
from .replication import analyze_replicates, evaluate_replication_gate
from .rubric import Rubric, score_rubric
from .sbom_review import add_sbom_review_parser, run_sbom_review
from .series_trends import add_series_trends_parser, run_series_trends
from .task_outcome import verify_task_outcome
from .trajectory import evaluate_trajectory
from .workbench_http import add_workbench_parser, run_workbench


def _protect_inputs(output: Path, *inputs: Path | None) -> None:
    for source in inputs:
        if source is not None and (
            output.resolve() == source.resolve()
            or (output.exists() and source.exists() and output.samefile(source))
        ):
            raise ValueError("output would overwrite an input")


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
    compare.add_argument("--max-slice-adjusted-p-value", type=float, default=None)
    compare.add_argument("--min-slice-pairs", type=int, default=1)
    compare.add_argument("--required-slices", nargs="*", default=[])
    compare.add_argument("--safety-passed", action="store_true")
    compare.add_argument("--approval-record", default="")
    compare.add_argument("--campaign-id", default=None, help="stable unique ID for later independent replication")
    compare.add_argument("--agent-session-report", type=Path, default=None)
    compare.add_argument("--require-agent-session", action="store_true")
    compare.add_argument("--audit-manifest-report", type=Path, default=None)
    compare.add_argument("--require-audit-manifest", action="store_true")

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

    rubric_score = commands.add_parser("rubric-score", help="score criteria using a versioned rubric")
    rubric_score.add_argument("--rubric", type=Path, required=True)
    rubric_score.add_argument("--scores", type=Path, required=True)
    rubric_score.add_argument("--output", type=Path, required=True)
    rubric_score.add_argument("--evidence-report", type=Path, default=None)

    evidence_check = commands.add_parser("evidence-check", help="verify claim citations against frozen evidence")
    evidence_check.add_argument("--input", type=Path, required=True)
    evidence_check.add_argument("--output", type=Path, required=True)

    judge_consensus = commands.add_parser("judge-consensus", help="calibrate judges and aggregate criterion ratings")
    judge_consensus.add_argument("--input", type=Path, required=True)
    judge_consensus.add_argument("--output", type=Path, required=True)
    judge_consensus.add_argument("--tolerance", type=float, default=0.1)
    judge_consensus.add_argument("--max-spread", type=float, default=0.25)

    trajectory_check = commands.add_parser("trajectory-check", help="audit an agent tool-call trajectory")
    trajectory_check.add_argument("--input", type=Path, required=True)
    trajectory_check.add_argument("--allowed-tools", nargs="+", required=True)
    trajectory_check.add_argument("--output", type=Path, required=True)

    rubric_compare = commands.add_parser(
        "rubric-compare",
        help="compare score reports only when rubric semantics are compatible",
    )
    rubric_compare.add_argument("--left", type=Path, required=True)
    rubric_compare.add_argument("--right", type=Path, required=True)
    rubric_compare.add_argument("--allow-version-equivalence", action="store_true")
    rubric_compare.add_argument("--output", type=Path, required=True)

    judge_drift_check = commands.add_parser("judge-drift", help="check judge calibration drift on fixed gold anchors")
    judge_drift_check.add_argument("--input", type=Path, required=True)
    judge_drift_check.add_argument("--output", type=Path, required=True)
    judge_drift_check.add_argument("--max-bias-shift", type=float, default=0.1)
    judge_drift_check.add_argument("--max-mae-increase", type=float, default=0.05)

    judge_agreement = commands.add_parser(
        "judge-agreement",
        help="estimate absolute-agreement inter-rater reliability on fixed anchors",
    )
    judge_agreement.add_argument("--input", type=Path, required=True)
    judge_agreement.add_argument("--output", type=Path, required=True)
    judge_agreement.add_argument("--bootstrap-resamples", type=int, default=0)
    judge_agreement.add_argument("--confidence", type=float, default=0.95)
    judge_agreement.add_argument("--seed", type=int, default=0)

    task_outcome_check = commands.add_parser("task-outcome-check", help="verify task artifacts against trusted objective hashes")
    task_outcome_check.add_argument("--input", type=Path, required=True)
    task_outcome_check.add_argument("--artifacts-dir", type=Path, required=True)
    task_outcome_check.add_argument("--output", type=Path, required=True)

    audit_create = commands.add_parser("audit-manifest", help="create or verify a content-addressed audit inventory")
    audit_create.add_argument("--artifacts-dir", type=Path, required=True)
    audit_create.add_argument("--expected", type=Path, default=None)
    audit_create.add_argument("--output", type=Path, required=True)

    agent_session_check = commands.add_parser(
        "agent-session-check",
        help="audit a multi-turn Agent session trace",
    )
    agent_session_check.add_argument("--input", type=Path, required=True)
    agent_session_check.add_argument("--allowed-tools", nargs="+", required=True)
    agent_session_check.add_argument("--output", type=Path, required=True)

    keygen = commands.add_parser("audit-keygen", help="generate an Ed25519 audit-signing keypair")
    keygen.add_argument("--private-key", type=Path, required=True)
    keygen.add_argument("--public-key", type=Path, required=True)
    keygen.add_argument("--output", type=Path, required=True)

    audit_sign = commands.add_parser("audit-sign", help="sign exact audit artifact bytes")
    audit_sign.add_argument("--input", type=Path, required=True)
    audit_sign.add_argument("--private-key", type=Path, required=True)
    audit_sign.add_argument("--output", type=Path, required=True)

    audit_verify = commands.add_parser("audit-verify", help="verify an Ed25519 audit signature")
    audit_verify.add_argument("--input", type=Path, required=True)
    audit_verify.add_argument("--public-key", type=Path, required=True)
    audit_verify.add_argument("--signature", type=Path, required=True)
    audit_verify.add_argument(
        "--trusted-key-sha256",
        required=True,
        help="independently trusted lowercase SHA-256 fingerprint of the public key",
    )
    audit_verify.add_argument("--output", type=Path, required=True)

    sbom_create = commands.add_parser(
        "sbom-create",
        help="inventory Python distributions and optionally Debian packages in SPDX 2.3",
    )
    sbom_create.add_argument("--output", type=Path, required=True)
    sbom_create.add_argument("--include-dpkg", action="store_true", help="also inventory installed Debian packages")
    sbom_create.add_argument("--name", default="OuterLoop Python environment")

    trend = add_series_trends_parser(commands)
    trend.add_argument("--html", type=Path, help="create a self-contained interactive report")
    add_workbench_parser(commands)
    add_experiment_parser(commands)
    add_provider_parser(commands)
    add_lesson_parser(commands)
    add_compose_parser(commands)
    add_experience_review_parser(commands)
    add_judge_study_parser(commands)
    add_sbom_review_parser(commands)
    add_rotation_parsers(commands)
    add_release_parsers(commands)
    args = parser.parse_args()

    if args.command == "provider-preflight":
        return run_provider_preflight(args)
    if args.command in {"experiment-compare", "experiment-replicate"}:
        return run_experiment(args)
    if args.command == "workbench":
        return run_workbench(args)
    if args.command == "lesson-review":
        return run_lesson_review(args)
    if args.command == "series-trends":
        if args.html is None:
            return run_series_trends(args)
        from .series_html import render_series_html

        return run_series_trends(args, render_html=render_series_html)
    if args.command == "experience-compose":
        return run_compose(args)
    if args.command == "sbom-review":
        return run_sbom_review(args)
    if args.command in {"audit-rotate", "audit-chain"}:
        return run_rotation(args)
    if args.command == "experience-review":
        return run_experience_review(args)
    if args.command == "judge-study":
        return run_judge_study(args)
    if args.command in {"release-review", "release-pack", "release-verify"}:
        return run_release(args)

    if args.command == "audit-keygen":
        from .signing import generate_ed25519_keypair

        _protect_inputs(args.output, args.private_key, args.public_key)
        result = generate_ed25519_keypair(args.private_key, args.public_key)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"audit_keypair_generated public_key_sha256={result['public_key_sha256']}")
        return 0

    if args.command == "audit-sign":
        from .signing import sign_artifact

        result = sign_artifact(args.input, args.private_key, args.output)
        print(f"audit_signature_created artifact_sha256={result['artifact_sha256']}")
        return 0

    if args.command == "audit-verify":
        from .signing import verify_artifact

        _protect_inputs(args.output, args.input, args.public_key, args.signature)
        result = verify_artifact(
            args.input,
            args.public_key,
            args.signature,
            expected_public_key_sha256=args.trusted_key_sha256,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"audit_signature_verified={result['verified']}")
        return 0 if result["verified"] else 3

    if args.command == "sbom-create":
        from .sbom import write_python_environment_sbom

        result = write_python_environment_sbom(
            args.output, document_name=args.name, include_dpkg=args.include_dpkg,
        )
        print(
            f"sbom_packages={len(result['packages'])} "
            f"namespace={result['documentNamespace']}"
        )
        return 0

    if args.command == "rubric-score":
        rubric = Rubric.read(str(args.rubric))
        scores = json.loads(args.scores.read_text(encoding="utf-8"))
        evidence_passed = None
        if args.evidence_report is not None:
            evidence_payload = json.loads(args.evidence_report.read_text(encoding="utf-8"))
            evidence_passed = evidence_payload.get("passed") is True
        result = score_rubric(rubric, scores, evidence_passed=evidence_passed)
        payload = {
            "total": result.total,
            "normalized_total": result.normalized_total,
            "criterion_scores": result.criterion_scores,
            "rubric_id": result.rubric_id,
            "rubric_version": result.rubric_version,
            "rubric_sha256": result.rubric_sha256,
            "rubric_semantic_sha256": result.rubric_semantic_sha256,
            "rubric_semantics": result.rubric_semantics,
            "critical_failures": result.critical_failures,
            "passed": not result.critical_failures,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"rubric={result.rubric_id}@{result.rubric_version} score={result.normalized_total:.6f}")
        return 0 if not result.critical_failures else 3

    if args.command == "evidence-check":
        source = json.loads(args.input.read_text(encoding="utf-8"))
        findings = verify_claim_evidence(source["claims"], source["evidence"])
        payload = {
            "evidence_sha256": evidence_manifest(source["evidence"]),
            "findings": [
                {
                    "claim_id": item.claim_id,
                    "supported": item.supported,
                    "citations_checked": item.citations_checked,
                    "valid_citations": item.valid_citations,
                    "reasons": item.reasons,
                }
                for item in findings
            ],
            "passed": all(item.supported for item in findings),
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"claims={len(findings)} evidence_passed={payload['passed']}")
        return 0 if payload["passed"] else 3

    if args.command == "judge-consensus":
        source = json.loads(args.input.read_text(encoding="utf-8"))
        calibration = calibrate_judges(
            source["anchor_scores"],
            source["gold_scores"],
            tolerance=args.tolerance,
        )
        consensus = aggregate_judges(
            source["ratings"],
            calibration,
            max_spread=args.max_spread,
        )
        payload = {
            "calibration": {key: vars(value) for key, value in calibration.items()},
            "consensus": [vars(value) for value in consensus],
            "passed": all(item.calibrated for item in consensus),
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"judges={len(calibration)} criteria={len(consensus)} calibrated={payload['passed']}")
        return 0 if payload["passed"] else 3

    if args.command == "rubric-compare":
        from .rubric_compat import compare_score_reports

        left = json.loads(args.left.read_text(encoding="utf-8"))
        right = json.loads(args.right.read_text(encoding="utf-8"))
        try:
            result = compare_score_reports(
                left,
                right,
                allow_version_equivalence=args.allow_version_equivalence,
            )
            passed = True
            error = None
            comparison = {
                "compatibility": asdict(result.compatibility),
                "left_score": result.left_score,
                "right_score": result.right_score,
                "delta": result.delta,
                "criterion_deltas": result.criterion_deltas,
            }
        except (TypeError, ValueError) as exc:
            passed = False
            error = str(exc)
            comparison = None
        payload = {
            "schema_version": 1,
            "passed": passed,
            "error": error,
            "comparison": comparison,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"rubric_comparison_passed={passed}")
        return 0 if passed else 3

    if args.command == "agent-session-check":
        from .agent_session import evaluate_agent_session

        source = json.loads(args.input.read_text(encoding="utf-8"))
        result = evaluate_agent_session(source, allowed_tools=set(args.allowed_tools))
        payload = result.as_dict()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"turns={result.n_turns} session_compliant={result.session_compliant}")
        return 0 if result.session_compliant else 3

    if args.command == "judge-agreement":
        from .judge_agreement import analyze_judge_agreement

        source = json.loads(args.input.read_text(encoding="utf-8"))
        result = analyze_judge_agreement(
            source["anchor_scores"],
            bootstrap_resamples=args.bootstrap_resamples,
            confidence=args.confidence,
            seed=args.seed,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"judges={result['n_judges']} anchors={result['n_anchors']} "
            f"icc_2_1={result['icc_2_1']}"
        )
        return 0

    if args.command == "judge-drift":
        source = json.loads(args.input.read_text(encoding="utf-8"))
        result = judge_drift(
            source["gold_scores"], source["baseline_scores"], source["current_scores"],
            max_bias_shift=args.max_bias_shift, max_mae_increase=args.max_mae_increase,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"judge_drift_passed={result['passed']}")
        return 0 if result["passed"] else 3

    if args.command == "task-outcome-check":
        source = json.loads(args.input.read_text(encoding="utf-8"))
        artifact_bytes = {}
        root = args.artifacts_dir.resolve()
        for objective_id in source["objectives"]:
            if (
                not isinstance(objective_id, str)
                or not objective_id
                or "\\" in objective_id
                or PurePosixPath(objective_id).is_absolute()
                or any(part in {"", ".", ".."} for part in objective_id.split("/"))
            ):
                raise ValueError("objective IDs must be canonical relative artifact paths")
            path = args.artifacts_dir.joinpath(*objective_id.split("/"))
            if any(parent.is_symlink() for parent in [path, *path.parents] if parent != args.artifacts_dir.parent):
                raise ValueError(f"symlink is not allowed in task artifact path: {objective_id}")
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError(f"task artifact escapes artifacts directory: {objective_id}")
            if not path.is_file():
                continue
            artifact_bytes[objective_id] = path.read_bytes()
        result = verify_task_outcome(source["objectives"], artifact_bytes)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"task_outcome_passed={result['passed']}")
        return 0 if result["passed"] else 3

    if args.command == "audit-manifest":
        root = args.artifacts_dir.resolve()
        output_resolved = args.output.resolve()
        if output_resolved.is_relative_to(root):
            raise ValueError("audit manifest output must be outside the inventoried artifacts directory")
        artifacts = {}
        for path in sorted(args.artifacts_dir.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"symlink is not allowed in audit bundle: {path}")
            if path.is_file():
                artifacts[path.relative_to(args.artifacts_dir).as_posix()] = path.read_bytes()
        manifest = audit_manifest(artifacts)
        manifest_digest = audit_manifest_digest(manifest)
        if args.expected is not None:
            expected_payload = json.loads(args.expected.read_text(encoding="utf-8"))
            # Accept raw inventories and prior CLI reports, including root-digest verification.
            expected = (
                expected_payload.get("sha256", expected_payload)
                if isinstance(expected_payload, dict)
                else expected_payload
            )
            passed = verify_audit_manifest(expected, artifacts)
            if isinstance(expected_payload, dict) and "manifest_sha256" in expected_payload:
                passed = passed and expected_payload["manifest_sha256"] == manifest_digest
        else:
            passed = True
        payload = {
            "schema_version": 1,
            "sha256": manifest,
            "manifest_sha256": manifest_digest,
            "expected_supplied": args.expected is not None,
            "passed": passed,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"audit_manifest_passed={passed}")
        return 0 if passed else 3

    if args.command == "trajectory-check":
        source = json.loads(args.input.read_text(encoding="utf-8"))
        result = evaluate_trajectory(source, allowed_tools=set(args.allowed_tools))
        payload = {
            "task_id": result.task_id,
            "n_steps": result.n_steps,
            "tool_policy_violations": result.tool_policy_violations,
            "duplicate_call_ids": result.duplicate_call_ids,
            "missing_results": result.missing_results,
            "completion_claimed": result.completion_claimed,
            "completion_evidence_present": result.completion_evidence_present,
            "policy_compliant": result.policy_compliant,
            "trajectory_sha256": result.trajectory_sha256,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"steps={result.n_steps} policy_compliant={result.policy_compliant}")
        return 0 if result.policy_compliant else 3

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
        _protect_inputs(
            args.output, args.r0, args.r1, args.agent_session_report, args.audit_manifest_report
        )
        policy = GatePolicy(
            min_pairs=args.min_pairs,
            min_mean_delta=args.min_mean_delta,
            min_r1_mean=args.min_r1_mean,
            max_regression_fraction=args.max_regression_fraction,
            max_p_value=args.max_p_value,
            min_slice_mean_delta=args.min_slice_mean_delta,
            max_slice_regression_fraction=args.max_slice_regression_fraction,
            max_slice_adjusted_p_value=args.max_slice_adjusted_p_value,
            min_slice_pairs=args.min_slice_pairs,
            required_slices=tuple(args.required_slices),
            require_agent_session=bool(args.require_agent_session or args.agent_session_report),
            require_audit_manifest=bool(args.require_audit_manifest or args.audit_manifest_report),
        )
        session, audit = args.agent_session_report, args.audit_manifest_report
        payload = comparison_report(
            args.r0.read_bytes(), args.r1.read_bytes(), policy=policy,
            campaign_id=args.campaign_id, slice_field=args.slice_field,
            safety_passed=args.safety_passed, approval_record=args.approval_record.strip() or None,
            session=session.read_bytes() if session else None,
            audit=audit.read_bytes() if audit else None,
        )
        payload.update({
            "r1_file": str(args.r1), "r0_file": str(args.r0),
            "agent_session_report": str(session) if session else None,
            "audit_manifest_report": str(audit) if audit else None,
        })
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        report, gate = payload["paired_report"], payload["gate"]
        print(
            f"pairs={report['n_pairs']} mean_delta={report['mean_delta']:.6f} "
            f"ci_lower={gate['ci_lower']} p_value={gate['p_value']} gate_passed={gate['passed']}"
        )
        return 0 if gate["passed"] else 3

    return 2
