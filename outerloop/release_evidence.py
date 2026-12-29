"""Portable, replayable release evidence. No command here activates a candidate."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .audit_bundle import audit_manifest, audit_manifest_digest
from .comparison import comparison_report, read_json
from .gates import GatePolicy
from .identity import sha256_bytes
from .key_rotation import add_chain_options, resolve_release_pin
from .sbom_review import review_sbom
from .signing import sign_artifact, verify_artifact

_REQUIRED = {"r0.json", "r1.json", "compare.json", "outerloop-image.spdx.json", "image-digest.txt"}
_DEPENDENCY_REVIEW = {"baseline.spdx.json", "sbom-rules.json", "sbom-review.json"}
_OPTIONAL = {"agent-session.json", "audit-manifest.json", "campaign-state.json"} | _DEPENDENCY_REVIEW
_SEALS = {"approval.json", "manifest.json", "manifest.sig.json"}


def _encode(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ValueError(f"missing or invalid {name}")
    return value


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular file: {path.name}")
    return path.read_bytes()


def _inputs(root: Path, *, sealed: bool = False) -> dict[str, bytes]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("evidence directory must be a real directory")
    names = {entry.name for entry in root.iterdir()}
    required = _REQUIRED | (_SEALS if sealed else set())
    if not required <= names or names - required - _OPTIONAL:
        raise ValueError(
            f"evidence file set mismatch: missing={sorted(required - names)}, "
            f"unexpected={sorted(names - required - _OPTIONAL)}"
        )
    return {name: _read(root / name) for name in sorted(names - _SEALS)}


def _validate_inventory(files: dict[str, bytes]) -> str:
    image = files["image-digest.txt"].decode("ascii")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}\n?", image):
        raise ValueError("invalid Docker image ID")
    sbom = read_json(files["outerloop-image.spdx.json"])
    packages = sbom.get("packages")
    if (
        sbom.get("spdxVersion") != "SPDX-2.3"
        or sbom.get("SPDXID") != "SPDXRef-DOCUMENT"
        or not isinstance(packages, list)
        or not packages
    ):
        raise ValueError("expected a non-empty SPDX 2.3 package inventory")
    _text(sbom.get("documentNamespace"), "SPDX namespace")
    ids = set()
    for package in packages:
        if not isinstance(package, dict):
            raise TypeError("invalid SPDX package")
        package_id = _text(package.get("SPDXID"), "SPDX package ID")
        if (
            not package_id.startswith("SPDXRef-")
            or package_id == "SPDXRef-DOCUMENT"
            or package_id in ids
        ):
            raise ValueError("invalid or duplicate SPDX package ID")
        ids.add(package_id)
        _text(package.get("name"), "package name")
        _text(package.get("versionInfo"), "package version")
    return image.rstrip("\n")


def _replay(files: dict[str, bytes]) -> dict:
    report = read_json(files["compare.json"])
    campaign = _text(report["campaign_id"], "campaign ID")
    config = report["policy"]
    if not isinstance(config, dict) or config.keys() != asdict(GatePolicy()).keys():
        raise ValueError("incomplete gate policy")
    # Only policies expressible by compare are replayable. Never take a resampling
    # budget or a disabled critical-task check from an untrusted input file.
    fixed = (
        "bootstrap_resamples",
        "permutation_resamples",
        "min_ci_lower",
        "require_zero_critical_regressions",
    )
    defaults = asdict(GatePolicy())
    if (
        any(_encode(config[k]) != _encode(defaults[k]) for k in fixed)
        or config["max_p_value"] is None
    ):
        raise ValueError("unsupported gate settings")
    if not isinstance(config["required_slices"], list):
        raise TypeError("invalid slice list")
    for label in config["required_slices"]:
        _text(label, "slice label")
    if report["slice_field"] is not None:
        _text(report["slice_field"], "slice field")
    session, audit = files.get("agent-session.json"), files.get("audit-manifest.json")
    if config["require_agent_session"] is not (session is not None) or config[
        "require_audit_manifest"
    ] is not (audit is not None):
        raise ValueError("missing or unbound session/audit report")
    if audit is not None:
        inventory = read_json(audit)
        if (
            inventory.get("expected_supplied") is not True
            or audit_manifest_digest(inventory["sha256"]) != inventory["manifest_sha256"]
        ):
            raise ValueError("invalid audit manifest root")
    if session is not None:
        trace = read_json(session)
        _text(trace.get("session_id"), "session ID")
        turns = trace.get("turn_hashes")
        if (
            trace.get("violations") != []
            or trace.get("final_status") != "completed"
            or trace.get("completion_claimed") is not True
            or trace.get("completion_evidence_present") is not True
            or type(trace.get("n_tool_calls")) is not int
            or trace["n_tool_calls"] < 0
            or type(trace.get("n_turns")) is not int
            or trace["n_turns"] < 1
            or not isinstance(turns, list)
            or len(turns) != trace["n_turns"]
            or any(
                not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
                for v in [*turns, trace.get("session_sha256")]
            )
        ):
            raise ValueError("invalid agent session report")
    if report["safety_evidence_supplied"] is not True:
        raise ValueError("safety evidence is required")
    record = report["approval_record"]
    if record is not None:
        _text(record, "approval record")
    expected = comparison_report(
        files["r0.json"],
        files["r1.json"],
        policy=GatePolicy(**config),
        campaign_id=campaign,
        slice_field=report["slice_field"],
        safety_passed=True,
        approval_record=record,
        session=session,
        audit=audit,
    )
    # Original paths are informational only. Never open a path named in a report.
    paths = {"r0_file", "r1_file", "agent_session_report", "audit_manifest_report"}
    if _encode({k: v for k, v in report.items() if k not in paths}) != _encode(expected):
        raise ValueError("comparison does not reproduce from the supplied evidence")
    # An unsigned review request may precede approval. All other gates must already pass.
    if expected["gate"]["reasons"] != (() if record else ("human_approval_missing",)):
        raise ValueError("comparison gate rejected the candidate")
    return expected


def _campaign_binding(raw: bytes, image: str, report: dict) -> dict:
    """Cross-check a completed Docker campaign without following any logged path."""
    state = read_json(raw)
    if state.get("status") != "completed" or state.get("phase") != "paired_verified":
        raise ValueError("campaign is incomplete")
    paired = dict(report["paired_report"])
    paired.pop("campaign_id")
    if _encode(state.get("paired_report")) != _encode(paired):
        raise ValueError("campaign paired results do not match the score exports")
    for field in ("r0", "r1", "collection", "sandbox", "evidence_receipt", "frozen"):
        if not isinstance(state.get(field), dict):
            raise TypeError(f"missing campaign {field}")
    r0, r1 = state["r0"], state["r1"]
    for name, arm in (("R0", r0), ("R1", r1)):
        _text(arm["session_id"], "session ID")
        if arm["name"] != name or arm["n_items"] != paired["n_pairs"]:
            raise ValueError("inconsistent campaign arm")
    if r0["session_id"] == r1["session_id"] or r1["model_spec"] == "task-bound":
        raise ValueError("campaign needs fresh sessions and an explicit model")
    for field in (
        "model_spec",
        "task_revision",
        "task_fingerprint",
        "scorer_revision",
        "run_config_sha256",
    ):
        if _text(r0[field], field) != r1[field]:
            raise ValueError(f"campaign configuration mismatch: {field}")
    receipt, sandbox = state["collection"], state["sandbox"]
    for record in (receipt, sandbox):
        if (
            record["image"] != image
            or type(record["exit_code"]) is not int
            or record["exit_code"] != 0
            or record["timed_out"] is not False
            or record["cleanup_verified"] is not True
        ):
            raise ValueError("campaign image or sandbox status mismatch")
    if (
        receipt["completed"] is not True
        or _text(receipt["container_name"], "container name") != sandbox["container_name"]
        or state["evidence_receipt"]["gold_excluded"] is not True
        or receipt["evidence_tree_sha256"] != state["evidence_receipt"]["tree_sha256"]
        or receipt["experience_tree_sha256"] != state["frozen"]["tree_sha256"]
    ):
        raise ValueError("campaign receipt mismatch")
    for digest in (
        receipt["evidence_tree_sha256"],
        receipt["experience_tree_sha256"],
        r0["instructions_sha256"],
        r1["instructions_sha256"],
        r1["run_config_sha256"],
    ):
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("missing campaign digest")
    return {
        "experience_tree_sha256": receipt["experience_tree_sha256"],
        "r1_instructions_sha256": r1["instructions_sha256"],
        "model_spec": r1["model_spec"],
    }


def review_request(files: dict[str, bytes]) -> dict:
    if _DEPENDENCY_REVIEW & files.keys():
        if not _DEPENDENCY_REVIEW <= files.keys():
            raise ValueError("dependency review requires the baseline, rules and review report")
        result = review_sbom(
            files["baseline.spdx.json"], files["outerloop-image.spdx.json"], files["sbom-rules.json"]
        )
        if _encode(result) != _encode(read_json(files["sbom-review.json"])):
            raise ValueError("dependency review does not reproduce")
        if result["decision"] != "no_listed_match":
            raise ValueError("dependency review has unresolved findings")
    image = _validate_inventory(files)
    report = _replay(files)
    return {
        "schema_version": 1,
        "campaign_id": report["campaign_id"],
        "image_id": image,
        "campaign_binding": (
            _campaign_binding(files["campaign-state.json"], image, report)
            if "campaign-state.json" in files
            else None
        ),
        "reviewed_sha256": audit_manifest(files),
        "approval_record": report["approval_record"] or "",
        "reviewer": "",
        "decision": "pending",
        "safety_passed": None,
    }


def _manifest(files: dict[str, bytes], approval_bytes: bytes) -> dict:
    request = review_request(files)
    approval = read_json(approval_bytes)
    reviewer = _text(approval.get("reviewer"), "reviewer")
    record = _text(approval.get("approval_record"), "approval record")
    if request["approval_record"] and request["approval_record"] != record:
        raise ValueError("approval record does not match comparison")
    request.update(
        reviewer=reviewer, approval_record=record, decision="approve", safety_passed=True
    )
    if _encode(approval) != _encode(request):
        raise ValueError("approval is missing, declined, or bound to different evidence")
    inventory = audit_manifest(files | {"approval.json": approval_bytes})
    return {
        "schema_version": 1,
        "kind": "outerloop-release-evidence",
        "campaign_id": request["campaign_id"],
        "image_id": request["image_id"],
        "approval_record": record,
        "campaign_binding": request["campaign_binding"],
        "sha256": inventory,
        "manifest_sha256": audit_manifest_digest(inventory),
    }


def pack_release(source: Path, approval: Path, private_key: Path, output: Path) -> dict:
    if output.resolve().is_relative_to(source.resolve()):
        raise ValueError("output must be outside the evidence directory")
    if output.exists() or output.is_symlink():
        raise FileExistsError("refusing to overwrite an evidence bundle")
    files = _inputs(source)
    approval_bytes = _read(approval)
    manifest = _manifest(files, approval_bytes)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir(mode=0o700)
        for name, raw in files.items():
            (stage / name).write_bytes(raw)
        (stage / "approval.json").write_bytes(approval_bytes)
        (stage / "manifest.json").write_bytes(_encode(manifest))
        sign_artifact(stage / "manifest.json", private_key, stage / "manifest.sig.json")
        stage.rename(output)
    return manifest


def verify_release(bundle: Path, public_key: Path, pin: str, campaign_id: str) -> dict:
    _text(pin, "trusted public-key fingerprint")
    _text(campaign_id, "expected campaign ID")
    if bundle.is_symlink() or not bundle.is_dir():
        raise ValueError("invalid bundle directory")
    manifest = _read(bundle / "manifest.json")
    read_json(_read(bundle / "manifest.sig.json"))
    verified = verify_artifact(
        bundle / "manifest.json",
        public_key,
        bundle / "manifest.sig.json",
        expected_public_key_sha256=pin,
    )
    if not verified["verified"] or verified["artifact_sha256"] != sha256_bytes(manifest):
        raise ValueError(f"signature rejected: {verified['findings']}")
    if read_json(manifest)["campaign_id"] != campaign_id:
        raise ValueError("unexpected campaign ID")
    files = _inputs(bundle, sealed=True)
    approval = _read(bundle / "approval.json")
    declared = read_json(manifest)
    if declared["sha256"] != audit_manifest(files | {"approval.json": approval}):
        raise ValueError("bundle file digest mismatch")
    if _encode(_manifest(files, approval)) != manifest:
        raise ValueError("signed manifest does not match replayed evidence")
    return declared


def add_release_parsers(commands) -> None:
    review = commands.add_parser("release-review", help="write a pending review request")
    pack = commands.add_parser("release-pack", help="seal explicitly reviewed evidence")
    for cmd in (review, pack):
        cmd.add_argument("--source", type=Path, required=True)
        cmd.add_argument("--output", type=Path, required=True)
    pack.add_argument("--approval", type=Path, required=True)
    pack.add_argument("--private-key", type=Path, required=True)
    verify = commands.add_parser("release-verify", help="authenticate and replay a sealed bundle")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--public-key", type=Path, required=True)
    verify.add_argument("--trusted-key-sha256", required=True)
    verify.add_argument("--campaign-id", required=True)
    add_chain_options(verify)


def run_release(args: argparse.Namespace) -> int:
    try:
        if args.command == "release-review":
            if args.output.resolve().is_relative_to(args.source.resolve()):
                raise ValueError("review must be outside the evidence directory")
            result = review_request(_inputs(args.source))
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("xb") as stream:
                stream.write(_encode(result))
            print("review=pending")
            return 0
        if args.command == "release-pack":
            manifest = pack_release(args.source, args.approval, args.private_key, args.output)
        else:
            manifest = verify_release(
                args.bundle,
                args.public_key,
                resolve_release_pin(args),
                args.campaign_id,
            )
        print(
            f"{args.command} manifest_sha256={manifest['manifest_sha256']} "
            f"campaign_bound={manifest['campaign_binding'] is not None}"
        )
        return 0
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, OverflowError) as exc:
        print(f"{args.command} rejected: {exc}", file=sys.stderr)
        return 3
