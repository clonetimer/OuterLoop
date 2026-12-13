"""R0 -> evolve -> R1 orchestration with admission gates.

Two gates are structural, not conventional:
  * only collection.json.completed=true admits freezing;
  * R1 gets a brand-new session identity with no source checkpoint/workspace.

A failed or interrupted evolution never receives a new budget automatically,
and recovery never re-runs a judge to pick a better verdict.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from campaigns.demo.evolve import GUIDANCE, prepare_evidence
from campaigns.demo.feedback import Feedback
from evolution.skills_evolve.runtime import build_evolution_task, freeze_experience


@dataclass
class RunResult:
    name: str
    session_id: str
    items: dict[str, dict]


@dataclass
class CampaignState:
    r0: RunResult | None = None
    evidence_receipt: dict | None = None
    collection: dict | None = None
    frozen: dict | None = None
    r1: RunResult | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "r0_session": self.r0.session_id if self.r0 else None,
            "evidence_tree": (self.evidence_receipt or {}).get("tree_sha256"),
            "collection_completed": bool((self.collection or {}).get("completed")),
            "experience_tree": (self.frozen or {}).get("tree_sha256"),
            "r1_session": self.r1.session_id if self.r1 else None,
            "notes": self.notes,
        }


def new_session(label: str) -> str:
    """Fresh, independent identity. Never derived from the source session."""
    return f"{label}-{uuid.uuid4().hex}"


def require_collection(collection_path: str | Path) -> dict:
    """Check the completion receipt; failure must not be treated as success."""
    path = Path(collection_path)
    if not path.is_file():
        raise ValueError("evolution collection receipt is missing")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("completed") is not True:
        raise ValueError("evolution did not complete; no new budget is granted")
    return data


def run_campaign(
    root: str | Path,
    *,
    feedback: Feedback,
    source_run: str | Path,
    r0_runner: Callable[[str], dict],
    researcher: Callable[[str | Path], None],
    r1_runner: Callable[[str, str | Path], dict],
) -> CampaignState:
    """Drive one full loop. Runner callables keep this module model-agnostic."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    state = CampaignState()

    r0_session = new_session("R0")
    state.r0 = RunResult("R0", r0_session, r0_runner(r0_session))
    state.notes.append("R0 finished with full scoring")

    evidence_dir = root / "evidence"
    state.evidence_receipt = prepare_evidence(source_run, evidence_dir, feedback)
    state.notes.append("evidence frozen with explicit audit omission")

    task_dir = root / "evolution_task"
    task = build_evolution_task(
        task_dir,
        "local/no-model@sha256:" + "0" * 64,
        3600,
        guidance=GUIDANCE,
        instruction_file="AGENTS.md",
    )
    state.notes.append("evolution task built; verifier disabled")

    collected_package = root / "collected_experience"
    collected_package.mkdir()
    researcher(collected_package)
    state.collection = require_collection(collected_package / "collection.json")

    frozen_dir = root / "frozen_experience"
    state.frozen = freeze_experience(collected_package, frozen_dir)
    state.notes.append("experience frozen after completion gate")

    r1_session = new_session("R1")
    if r1_session == r0_session:
        raise AssertionError("R1 must not reuse the source session")
    state.r1 = RunResult("R1", r1_session, r1_runner(r1_session, frozen_dir))
    state.notes.append("R1 ran in a fresh session with only the frozen package injected")
    return state


__all__ = ["CampaignState", "RunResult", "new_session", "require_collection", "run_campaign"]
