"""End-to-end local demo: R0 -> evolve -> R1 -> paired report, no real model.

The research agent here is a deterministic local stub: it reads the evidence
and writes a minimal, evidence-grounded package. That is *not* a real model
run; it exists to prove the data contracts and gates are wired correctly.

    python examples/run_demo.py
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from campaigns.demo.campaign import CampaignState, new_session, require_collection
from campaigns.demo.evolve import GUIDANCE, prepare_evidence
from campaigns.demo.feedback import extract
from evolution.skills_evolve.evidence import EvidenceSnapshot
from evolution.skills_evolve.isolation import require_isolation
from evolution.skills_evolve.runtime import build_evolution_task, evolution_job_config, freeze_experience
from tools.verify_pair import analyze

ROOT = Path(__file__).resolve().parent / "demo_run"


def make_source_run(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    trajectory = (
        "Run trajectory (synthetic, demo only)\n"
        "Observed: samples with a repeated formatting prefix were extracted incorrectly.\n"
        "Observed: responses truncated at the token limit were scored as wrong.\n"
        "Hypothesis: checking the stop reason before extracting may help.\n"
        "Counter-observation: some correct answers also had prefix noise.\n"
    )
    (path / "trajectory.txt").write_text(trajectory, encoding="utf-8")
    (path / "audit").mkdir()
    (path / "audit/report.json").write_text('{"verdict":"do not feed"}', encoding="utf-8")
    (path / "feedback.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {"sample_id": "s1", "status": "completed", "raw_score": 1, "response": "A", "final_accuracy": 0.5},
                {"sample_id": "s2", "status": "completed", "raw_score": 0, "response": "B", "final_accuracy": 0.5},
                {"sample_id": "s3", "status": "completed", "raw_score": 1, "response": "C", "final_accuracy": 0.5},
                {"sample_id": "s4", "status": "completed", "raw_score": 0, "response": "D", "final_accuracy": 0.5},
            ]
        ),
        encoding="utf-8",
    )


def stub_researcher(collected: Path) -> None:
    """Deterministic stand-in for a research agent. No weights are touched."""
    (collected / "AGENTS.md").write_text(
        "# Experience notes\n\n"
        "Applies when: a response ends with a truncation stop reason.\n"
        "Action: check the stop reason before extracting an answer.\n"
        "Check: confirm the extracted answer is present in the response text.\n"
        "Failure boundary: if the response is complete, do not apply this rule.\n",
        encoding="utf-8",
    )
    # The collection receipt lives OUTSIDE the frozen experience package.
    (ROOT / "collection.json").write_text(
        json.dumps({"completed": True, "errors": []}), encoding="utf-8"
    )


def r0_runner(session: str) -> dict:
    return {
        "session": session,
        "scores": {"s1": 1, "s2": 0, "s3": 1, "s4": 0},
    }


def r1_runner(session: str, frozen: Path) -> dict:
    return {
        "session": session,
        "injected_experience": str(frozen),
        "scores": {"s1": 1, "s2": 1, "s3": 1, "s4": 0},
    }


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(parents=True)

    source = ROOT / "source_run"
    make_source_run(source)
    feedback = extract(source / "feedback.jsonl")
    print(f"feedback: n={feedback.summary['n']} accuracy={feedback.summary['accuracy']}")

    state = CampaignState()
    state.r0_session = new_session("R0")
    state.r0 = r0_runner(state.r0_session)

    evidence_dir = ROOT / "evidence"
    state.evidence_receipt = prepare_evidence(source, evidence_dir, feedback, secrets=())
    print(f"evidence tree: {state.evidence_receipt['tree_sha256']}")
    print(f"evidence omitted: {state.evidence_receipt['omitted']}")
    manifest = json.loads((evidence_dir / "evidence.json").read_text(encoding="utf-8"))
    truthy = manifest.get("audit") is None
    print(f"audit excluded: {truthy}")

    task_dir = ROOT / "evolution_task"
    task = build_evolution_task(
        task_dir,
        "local/demo@sha256:" + "0" * 64,
        3600,
        guidance=GUIDANCE,
        instruction_file="AGENTS.md",
    )
    agent = {"base_url": "http://127.0.0.1:8765", "kwargs": {"disable_web_search": True}}
    job = evolution_job_config(task_dir, evidence_dir, agent, "demo-evo", ROOT, 3600)
    require_isolation(job, task["task_toml"])
    print("isolation invariants: OK")

    collected = ROOT / "collected_experience"
    collected.mkdir()
    stub_researcher(collected)
    state.collection = require_collection(ROOT / "collection.json")

    frozen = ROOT / "frozen_experience"
    state.frozen = freeze_experience(collected, frozen)
    print(f"frozen experience: {state.frozen['tree_sha256']}")

    state.r1_session = new_session("R1")
    state.r1 = r1_runner(state.r1_session, frozen)
    print(f"sessions: R0={state.r0_session} R1={state.r1_session}")
    print("fresh session:", state.r0_session != state.r1_session)

    pair_dir = ROOT / "paired"
    pair_dir.mkdir()
    with (pair_dir / "per_item_without.csv").open("w", encoding="utf-8", newline="") as fh:
        fh.write("arm,item_id,verdict,score\n")
        for i, s in state.r0["scores"].items():
            fh.write(f"without,{i},{'ok' if s else 'bad'},{s}\n")
    with (pair_dir / "per_item_with.csv").open("w", encoding="utf-8", newline="") as fh:
        fh.write("arm,item_id,verdict,score\n")
        for i, s in state.r1["scores"].items():
            fh.write(f"with,{i},{'ok' if s else 'bad'},{s}\n")

    result = analyze(
        [
            {"arm": "with", "item_id": i, "verdict": "ok", "score": str(s)}
            for i, s in state.r1["scores"].items()
        ],
        [
            {"arm": "without", "item_id": i, "verdict": "ok", "score": str(s)}
            for i, s in state.r0["scores"].items()
        ],
    )
    print()
    print(f"paired delta: {result['delta']:+.3f} over {result['n_pairs']} items")
    print(result["verdict_text"])
    print()
    print("NOTE: the 'improvement' here is produced by a deterministic stub,")
    print("      not a real research model. It validates plumbing, not quality.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
