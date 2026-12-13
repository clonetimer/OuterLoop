"""One-shot R0 -> evidence -> evolution -> freeze -> fresh R1 campaign state machine."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .evidence import load_evidence_snapshot
from .experience import freeze_experience
from .identity import tree_digest
from .paired import compare_rows


@dataclass
class RunResult:
    name: str
    session_id: str
    items: list[dict]
    log_path: str | None = None

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "session_id": self.session_id,
            "n_items": len(self.items),
            "log_path": self.log_path,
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

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "phase": self.phase,
            "r0": self.r0.as_dict() if self.r0 else None,
            "evidence_receipt": self.evidence_receipt,
            "collection": self.collection,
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
    if data.get("completed") is not True:
        raise ValueError("evolution did not complete; no new R1 budget is granted")
    if package_path.is_symlink() or not package_path.is_dir():
        raise ValueError("collected experience directory is missing")
    expected = data.get("experience_tree_sha256")
    if not expected or tree_digest(package_path) != expected:
        raise ValueError("collection receipt does not seal the experience package")
    return data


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
    researcher: Callable[[Path, Path], None],
    r1_runner: Callable[[str, Path, Path], dict],
) -> CampaignState:
    """Execute exactly one campaign. Failed/interrupted campaigns are not auto-retried.

    The researcher writes its package to collected/experience and a separate
    collected/collection.json receipt with completed=true and the package tree hash.
    R1 receives only the frozen experience directory, never the R0 workspace.
    """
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
        researcher(evidence_dir, experience_dir)
        state.collection = require_collection(collected / "collection.json", experience_dir)
        state.phase = "collection_complete"
        state.notes.append("collection completion receipt verified before freezing")
        _write_state(state_file, state)

        frozen_dir = base / "frozen_experience"
        state.frozen = freeze_experience(experience_dir, frozen_dir)
        state.phase = "experience_frozen"
        state.notes.append("experience copied, re-verified, and sealed read-only")
        _write_state(state_file, state)

        r1_session = new_session("R1")
        if r1_session == r0_session:
            raise AssertionError("R1 must not reuse the R0 session identity")
        r1_dir = base / "R1"
        r1_dir.mkdir()
        r1_data = r1_runner(r1_session, frozen_dir, r1_dir)
        state.r1 = RunResult(
            name="R1",
            session_id=r1_session,
            items=r1_data["items"],
            log_path=r1_data.get("log_path"),
        )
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
    except Exception as exc:
        state.status = "failed"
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
]
