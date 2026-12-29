"""One-shot R0 -> evidence -> evolution -> freeze -> fresh R1 campaign state machine."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .docker_sandbox import SandboxResult, _completed_successfully, _validate_image
from .evidence import load_evidence_snapshot
from .experience import ExperienceSpec, freeze_experience
from .identity import sha256_bytes, tree_digest
from .inspect_runtime import _experience_instructions
from .paired import compare_rows
from .token_budget import TokenBudget


@dataclass
class RunResult:
    name: str
    session_id: str
    items: list[dict]
    log_path: str | None = None
    task_fingerprint: str | None = None
    task_revision: str | None = None
    scorer_revision: str | None = None
    model_spec: str | None = None
    run_config_sha256: str | None = None
    instructions_sha256: str | None = None

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "session_id": self.session_id,
            "n_items": len(self.items),
            "log_path": self.log_path,
            "task_fingerprint": self.task_fingerprint,
            "task_revision": self.task_revision,
            "scorer_revision": self.scorer_revision,
            "model_spec": self.model_spec,
            "run_config_sha256": self.run_config_sha256,
            "instructions_sha256": self.instructions_sha256,
        }


@dataclass
class CampaignState:
    status: str = "created"
    phase: str = "created"
    r0: RunResult | None = None
    evidence_receipt: dict | None = None
    collection: dict | None = None
    frozen: dict | None = None
    r1: RunResult | None = None
    paired_report: dict | None = None
    notes: list[str] = field(default_factory=list)
    failure: str | None = None
    sandbox: dict | None = None

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "phase": self.phase,
            "r0": self.r0.as_dict() if self.r0 else None,
            "evidence_receipt": self.evidence_receipt,
            "collection": self.collection,
            "sandbox": self.sandbox,
            "frozen": self.frozen,
            "r1": self.r1.as_dict() if self.r1 else None,
            "paired_report": self.paired_report,
            "notes": list(self.notes),
            "failure": self.failure,
        }


def new_session(label: str) -> str:
    """Create an independent session identity; never derive R1 from R0."""
    if not label or not label.replace("-", "").isalnum():
        raise ValueError("session label must be a simple identifier")
    return f"{label}-{uuid.uuid4().hex}"


def require_collection(collection_path: str | Path, experience_dir: str | Path) -> dict:
    """Require a completed receipt outside the experience package and verify its seal."""
    receipt_path = Path(collection_path)
    package_path = Path(experience_dir)
    if receipt_path.is_symlink() or not receipt_path.is_file():
        raise ValueError("evolution collection receipt is missing or unsafe")
    if receipt_path.resolve().is_relative_to(package_path.resolve()):
        raise ValueError("collection receipt must be outside the frozen experience package")
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("completed") is not True
        or not _completed_successfully(
            data.get("exit_code"),
            data.get("timed_out"),
            data.get("container_name"),
            data.get("cleanup_verified"),
        )
    ):
        raise ValueError("evolution did not complete in the approved sandbox; no new R1 budget is granted")
    _validate_image(data.get("image"))
    if package_path.is_symlink() or not package_path.is_dir():
        raise ValueError("collected experience directory is missing")
    expected = data.get("experience_tree_sha256")
    if not expected or tree_digest(package_path) != expected:
        raise ValueError("collection receipt does not seal the experience package")
    return data


def write_collection_receipt(
    collection_dir: str | Path,
    experience_dir: str | Path,
    sandbox_result: SandboxResult,
) -> dict:
    """Host-side completion receipt; the untrusted container cannot self-attest."""
    if not sandbox_result.succeeded:
        raise ValueError("evolution sandbox did not complete successfully")
    try:
        _validate_image(sandbox_result.image)
    except ValueError as exc:
        raise ValueError("collection receipt requires an immutable sandbox image digest") from exc
    collection_root = Path(collection_dir)
    package = Path(experience_dir)
    if package.is_symlink() or not package.is_dir():
        raise ValueError("sandbox did not produce an experience package")
    if collection_root.is_symlink() or not collection_root.is_dir():
        raise ValueError("collection output directory is missing")
    receipt_path = collection_root / "collection.json"
    if receipt_path.exists() or receipt_path.is_symlink():
        raise ValueError("collection receipt is host-owned and must not be supplied by the container")
    digest = tree_digest(package)
    summary = ExperienceSpec(package, digest).verify()
    receipt = {
        "completed": True,
        "exit_code": sandbox_result.exit_code,
        "timed_out": False,
        "image": sandbox_result.image,
        "container_name": sandbox_result.container_name,
        "cleanup_verified": sandbox_result.cleanup_verified,
        "experience_tree_sha256": digest,
        "experience_files": summary["files"],
        "experience_bytes": summary["bytes"],
        "evidence_tree_sha256": sandbox_result.evidence_tree_sha256,
    }
    temporary = receipt_path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(receipt, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(receipt_path)
    return receipt


def _write_state(path: Path, state: CampaignState) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(state.as_dict(), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def run_campaign(
    root: str | Path,
    *,
    source_run: str | Path,
    r0_runner: Callable[[str, Path], dict],
    evidence_builder: Callable[[str | Path, Path, RunResult], dict],
    researcher: Callable[[Path, Path], SandboxResult],
    r1_runner: Callable[[str, Path, Path], dict],
    max_context_bytes: int | None = None,
    token_budget: TokenBudget | None = None,
    lesson_policy: bytes | None = None,
) -> CampaignState:
    """Execute exactly one campaign. Failed/interrupted campaigns are not auto-retried.

    The researcher writes its package to collected/experience. Only the host
    writes collected/collection.json after verifying completion and cleanup.
    R1 receives only the frozen experience directory, never the R0 workspace.
    """
    if max_context_bytes is not None and (type(max_context_bytes) is not int or max_context_bytes < 1):
        raise ValueError("max_context_bytes must be a positive integer")
    if token_budget is not None and not isinstance(token_budget, TokenBudget):
        raise TypeError("token_budget must be a TokenBudget")
    if lesson_policy is not None and not isinstance(lesson_policy, bytes):
        raise TypeError("lesson_policy must be policy JSON bytes")
    preflight = any(x is not None for x in (max_context_bytes, token_budget, lesson_policy))
    base = Path(root)
    if base.exists():
        raise ValueError("campaign root already exists; automatic retry is forbidden")
    if not Path(source_run).is_dir():
        raise ValueError("source R0 run directory is missing")
    base.mkdir(parents=True)
    state = CampaignState()
    state_file = base / "campaign-state.json"
    _write_state(state_file, state)

    try:
        r0_session = new_session("R0")
        r0_dir = base / "R0"
        r0_dir.mkdir()
        r0_data = r0_runner(r0_session, r0_dir)
        state.r0 = RunResult(
            name="R0",
            session_id=r0_session,
            items=r0_data["items"],
            log_path=r0_data.get("log_path"),
            task_fingerprint=r0_data.get("task_fingerprint"),
            task_revision=r0_data.get("task_revision"),
            scorer_revision=r0_data.get("scorer_revision"),
            model_spec=r0_data.get("model_spec"),
            run_config_sha256=r0_data.get("run_config_sha256"),
            instructions_sha256=r0_data.get("instructions_sha256"),
        )
        state.phase = "r0_complete"
        state.notes.append("R0 complete; original per-item scores retained without rescoring")
        _write_state(state_file, state)

        evidence_dir = base / "evidence"
        builder_receipt = evidence_builder(source_run, evidence_dir, state.r0)
        manifest, _evidence_text, evidence_tree = load_evidence_snapshot(
            evidence_dir,
            require_gold_excluded=True,
        )
        if builder_receipt.get("tree_sha256") and builder_receipt["tree_sha256"] != evidence_tree:
            raise ValueError("evidence builder receipt does not match the frozen evidence tree")
        state.evidence_receipt = {
            "tree_sha256": evidence_tree,
            "source_run_id": manifest["source_run_id"],
            "task_revision": manifest["task_revision"],
            "gold_excluded": True,
            "files": manifest["files"],
            "omitted": manifest.get("omitted", []),
        }
        state.phase = "evidence_frozen"
        state.notes.append("evidence frozen by campaign-owned explicit selection")
        _write_state(state_file, state)

        collected = base / "collected"
        experience_dir = collected / "experience"
        collected.mkdir()
        sandbox_result = researcher(evidence_dir, experience_dir)
        state.sandbox = sandbox_result.diagnostics()
        if (
            sandbox_result.evidence_tree_sha256 != evidence_tree
            or tree_digest(evidence_dir) != evidence_tree
        ):
            raise ValueError("evolution sandbox used a different evidence snapshot")
        write_collection_receipt(collected, experience_dir, sandbox_result)
        state.collection = require_collection(collected / "collection.json", experience_dir)
        state.phase = "collection_complete"
        state.notes.append("collection completion receipt verified before freezing")
        _write_state(state_file, state)

        frozen_dir = base / "frozen_experience"
        state.frozen = freeze_experience(experience_dir, frozen_dir)
        state.phase = "experience_frozen"
        state.notes.append("experience copied, re-verified, and sealed read-only")
        _write_state(state_file, state)

        if tree_digest(frozen_dir) != state.frozen["tree_sha256"]:
            raise ValueError("frozen experience changed before R1 execution")
        if preflight:
            text = _experience_instructions(frozen_dir)
            context = text.encode("utf-8")
            state.frozen.update(context_bytes=len(context), context_sha256=sha256_bytes(context))
            if max_context_bytes is not None:
                state.frozen["max_context_bytes"] = max_context_bytes
                if len(context) > max_context_bytes:
                    raise ValueError("frozen context exceeds the configured R1 byte budget")
            if lesson_policy is not None:
                from .lesson_review import review_frozen_lessons

                review = review_frozen_lessons(
                    frozen_dir, expected_tree_sha256=state.frozen["tree_sha256"],
                    policy=lesson_policy,
                )
                state.frozen["lesson_review"] = review
                if review["passed"] is not True:
                    raise ValueError(f"lesson review blocked R1: {review['decision']}")
            if token_budget is not None:
                receipt = token_budget.measure(text, model_spec=state.r0.model_spec)
                state.frozen["token_budget"] = receipt
                if receipt["passed"] is not True:
                    raise ValueError("frozen context exceeds the configured R1 token budget")
            if tree_digest(frozen_dir) != state.frozen["tree_sha256"]:
                raise ValueError("frozen content changed during preflight")
            _write_state(state_file, state)
        r1_session = new_session("R1")
        if r1_session == r0_session:
            raise AssertionError("R1 must not reuse the R0 session identity")
        r1_dir = base / "R1"
        r1_dir.mkdir()
        r1_data = r1_runner(r1_session, frozen_dir, r1_dir)
        if tree_digest(frozen_dir) != state.frozen["tree_sha256"]:
            raise ValueError("R1 modified the frozen experience package")
        state.r1 = RunResult(
            name="R1",
            session_id=r1_session,
            items=r1_data["items"],
            log_path=r1_data.get("log_path"),
            task_fingerprint=r1_data.get("task_fingerprint"),
            task_revision=r1_data.get("task_revision"),
            scorer_revision=r1_data.get("scorer_revision"),
            model_spec=r1_data.get("model_spec"),
            run_config_sha256=r1_data.get("run_config_sha256"),
            instructions_sha256=r1_data.get("instructions_sha256"),
        )
        if preflight and state.r1.instructions_sha256 != state.frozen["context_sha256"]:
            raise ValueError("R1 must report the exact budgeted instruction digest")
        for field_name in (
            "model_spec",
            "run_config_sha256",
            "task_fingerprint",
            "task_revision",
            "scorer_revision",
        ):
            before = getattr(state.r0, field_name)
            after = getattr(state.r1, field_name)
            if (before is None) != (after is None):
                raise ValueError(f"R0/R1 evaluation provenance is missing from one arm: {field_name}")
            if before is not None and before != after:
                raise ValueError(f"R0/R1 evaluation provenance mismatch: {field_name}")
        state.phase = "r1_complete"
        state.notes.append("R1 ran in a fresh session with only the frozen package injected")
        _write_state(state_file, state)

        report = compare_rows(state.r1.items, state.r0.items)
        state.paired_report = asdict(report)
        state.phase = "paired_verified"
        state.status = "completed"
        state.notes.append("all paired items reported; no verdict was recomputed or selected")
        _write_state(state_file, state)
        return state
    except (Exception, KeyboardInterrupt, SystemExit) as exc:
        state.status = "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed"
        state.failure = f"{type(exc).__name__}: {exc}"
        state.notes.append("campaign stopped; no automatic retry or additional evolution budget")
        _write_state(state_file, state)
        raise


__all__ = [
    "CampaignState",
    "RunResult",
    "new_session",
    "require_collection",
    "run_campaign",
    "write_collection_receipt",
]
