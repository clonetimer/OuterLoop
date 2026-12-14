"""Human-approved, fail-closed multi-generation content evolution orchestration."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .campaign import CampaignState
from .gates import GateResult
from .registry import ContentRegistry


@dataclass
class EvolutionSeriesState:
    status: str = "created"
    generations: list[dict] = field(default_factory=list)
    active_version: str | None = None
    stopped_reason: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _persist(path: Path, state: EvolutionSeriesState) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(state.as_dict(), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def run_evolution_series(
    root: str | Path,
    *,
    registry: ContentRegistry,
    campaign_runner: Callable[[int, str | None, Path], CampaignState],
    gate_evaluator: Callable[[CampaignState], GateResult],
    approval_provider: Callable[[int, CampaignState, GateResult], str | None],
    max_generations: int = 3,
) -> EvolutionSeriesState:
    """Run sequential candidate generations with a fresh campaign and human approval per promotion.

    Each generation gets a unique campaign directory and the currently active version
    as its declared parent. A completed candidate is registered immutably even when
    its evaluation gate rejects it, preserving auditability. Only a passing gate
    plus a non-empty approval record can move the active pointer. The next generation
    starts only after that activation succeeds. There are no automatic retries.
    """
    base = Path(root)
    if base.exists():
        raise ValueError("evolution series root already exists; automatic retry is forbidden")
    if not 1 <= max_generations <= 100:
        raise ValueError("max_generations must be between 1 and 100")
    if not callable(campaign_runner) or not callable(gate_evaluator) or not callable(approval_provider):
        raise TypeError("campaign_runner, gate_evaluator, and approval_provider must be callable")

    base.mkdir(parents=True)
    state = EvolutionSeriesState(active_version=registry.active_version)
    state_path = base / "series-state.json"
    _persist(state_path, state)

    for index in range(1, max_generations + 1):
        generation_root = base / f"generation-{index:03d}"
        parent_version = registry.active_version
        record = {
            "generation": index,
            "parent_version": parent_version,
            "status": "running",
        }
        state.generations.append(record)
        state.status = "running"
        _persist(state_path, state)

        try:
            campaign = campaign_runner(index, parent_version, generation_root)
            if not isinstance(campaign, CampaignState):
                raise TypeError("campaign_runner must return CampaignState")
            if campaign.status != "completed" or not campaign.frozen:
                raise ValueError("generation campaign did not complete and freeze its candidate")
            if campaign.collection is None:
                raise ValueError("generation campaign has no host-verified collection receipt")

            proposal_path = generation_root / "frozen_experience" / "metadata" / "proposal.json"
            if proposal_path.is_symlink() or not proposal_path.is_file():
                raise ValueError("frozen generation lacks its proposal provenance receipt")
            proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
            if proposal.get("parent_version") != parent_version:
                raise ValueError("candidate parent_version does not match the active series version")

            gate = gate_evaluator(campaign)
            if not isinstance(gate, GateResult):
                raise TypeError("gate_evaluator must return GateResult")
            candidate_path = registry.register_proposal(generation_root / "frozen_experience")
            record.update({
                "campaign_status": campaign.status,
                "paired_report": campaign.paired_report,
                "candidate_path": str(candidate_path),
                "candidate_version": proposal.get("version"),
                "gate": asdict(gate),
            })

            if not gate.passed:
                record["status"] = "rejected"
                state.stopped_reason = f"generation_{index}_release_gate_rejected"
                state.status = "stopped"
                _persist(state_path, state)
                break

            approval = approval_provider(index, campaign, gate)
            if not isinstance(approval, str) or not approval.strip():
                record["status"] = "awaiting_human_approval"
                state.stopped_reason = f"generation_{index}_human_approval_missing"
                state.status = "stopped"
                _persist(state_path, state)
                break

            activation = registry.activate(
                proposal["version"],
                approval=approval.strip(),
                gate_passed=gate.passed,
            )
            record["activation"] = activation
            record["status"] = "promoted"
            state.active_version = registry.active_version
            _persist(state_path, state)

        except Exception as exc:
            record["status"] = "failed"
            record["failure"] = f"{type(exc).__name__}: {exc}"
            state.status = "failed"
            state.stopped_reason = f"generation_{index}_failed"
            _persist(state_path, state)
            raise

    else:
        state.status = "completed"
        state.stopped_reason = "max_generations_reached"

    if state.status == "running":
        state.status = "completed"
        state.stopped_reason = "series_finished"
    _persist(state_path, state)
    return state


__all__ = ["EvolutionSeriesState", "run_evolution_series"]
