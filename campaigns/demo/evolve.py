"""Campaign-owned evidence selection and analysis guidance.

The shared layer never decides what counts as evidence. Here the demo
campaign: (a) selects only the feedback file and a run trajectory, (b) writes
an explicit audit exclusion, and (c) supplies task guidance that separates
observations from hypotheses.
"""

from __future__ import annotations

import json
from pathlib import Path

from campaigns.demo.feedback import Feedback
from evolution.skills_evolve.evidence import EvidenceSnapshot

GUIDANCE = """Evidence policy for this campaign:
- Read trajectory.txt and analysis-input.json only. Files listed under omitted in
  evidence.json were excluded on purpose; their absence is not evidence of success.
- Start from the per-item statistics in analysis-input.json. Before attributing a
  failure, compare the successful and failed samples and the run's own code.
- Separate OBSERVATION (what the log shows) from HYPOTHESIS (why you think it
  happened). Never infer a cause solely from a wrong answer.
- The experience package must not contain sample IDs, answers, per-item
  predictions, raw scores, credentials or private paths.
- Write conditions, actions, checks and failure boundaries -- not task-specific
  labels. If evidence is insufficient, omit the advice.
"""

AUDIT_NOTE = {"feedback": {"source": "demo"}, "audit": None}


def prepare_evidence(
    source_run: str | Path,
    evidence_dir: str | Path,
    feedback: Feedback,
    *,
    secrets: tuple[str, ...] = (),
    trajectory_name: str = "trajectory.txt",
) -> dict:
    snapshot = EvidenceSnapshot(source_run, evidence_dir, secrets=secrets)

    # Required evidence first; optional evidence second (one-hand ordering rule).
    prepared = json.dumps(
        {"summary": feedback.summary, "samples": feedback.rows},
        ensure_ascii=False,
        indent=2,
    )
    if not snapshot.add_text("analysis-input.json", prepared, required=True):
        raise ValueError("could not add required feedback evidence")
    if not snapshot.copy(
        Path(source_run) / trajectory_name, "trajectory.txt", required=True
    ):
        raise ValueError("could not add required trajectory evidence")

    # Audit material is explicitly excluded, never fed to evolution.
    snapshot.omit("audit/report.json")
    return snapshot.freeze(**AUDIT_NOTE)


__all__ = ["GUIDANCE", "AUDIT_NOTE", "prepare_evidence"]
