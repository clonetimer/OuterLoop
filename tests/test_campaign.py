import json

import pytest

from outerloop import EvidenceSnapshot, SandboxResult, run_campaign
from outerloop.identity import tree_digest


def _build_evidence(source_run, evidence_dir, r0):
    snapshot = EvidenceSnapshot(source_run, evidence_dir)
    snapshot.add_file(source_run / "trace.txt", "trace.txt", required=True)
    return snapshot.freeze(
        source_run_id=r0.session_id,
        task_revision="task-v1",
        gold_excluded=True,
    )


def _researcher(completed=True):
    def run(evidence_dir, experience_dir):
        experience_dir.mkdir()
        (experience_dir / "CLAUDE.md").write_text(
            "Use evidence-based validation steps.", encoding="utf-8"
        )
        return SandboxResult(
            image="sha256:" + "a" * 64,
            exit_code=0 if completed else 1,
            timed_out=False,
            stdout="",
            stderr="",
            evidence_tree_sha256=tree_digest(evidence_dir),
            duration_seconds=0.01,
        )
    return run
