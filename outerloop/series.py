"""Human-approved, fail-closed multi-generation content evolution orchestration."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .campaign import CampaignState
from .experience_review import _campaign_chain
from .gates import GateResult
from .identity import sha256_bytes, tree_digest
from .paired import compare_rows
from .registry import ContentRegistry
from .series_trends import _retention_result, _summarize_chain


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


def _historical_gate(
    roots: list[Path], pins: list[str], campaign: CampaignState, limit: float
) -> dict:
    """Replay this series only. Never use scores returned solely by a callback."""
    entries, states = _campaign_chain(roots)
    if [entry["state_sha256"] for entry in entries[:-1]] != pins:
        raise ValueError("previously evaluated campaign state changed")
    if campaign.r0 is None or campaign.r1 is None:
        raise ValueError("historical retention requires both live campaign arms")
    current = states[-1]
    if json.dumps(current, sort_keys=True) != json.dumps(campaign.as_dict(), sort_keys=True):
        raise ValueError("returned campaign does not match its saved state")
    replay = asdict(compare_rows(campaign.r1.items, campaign.r0.items))
    if json.dumps(replay, sort_keys=True) != json.dumps(current["paired_report"], sort_keys=True):
        raise ValueError("live campaign scores do not match the saved paired report")
    trend = _summarize_chain(entries, states, allow_first=True)
    latest = trend["generations"][-1]
    for root, entry in zip(roots, trend["generations"], strict=True):
        if tree_digest(root / "evidence") != entry["evidence_tree_sha256"]:
            raise ValueError("campaign evidence tree changed")
    return _retention_result(latest, limit)


def _verify_before_activation(
    roots: list[Path], pins: list[str], candidate: Path, history: dict
) -> None:
    for root, digest in zip(roots, pins, strict=True):
        saved = root / "campaign-state.json"
        if (
            root.is_symlink()
            or saved.is_symlink()
            or not saved.is_file()
            or sha256_bytes(saved.read_bytes()) != digest
        ):
            raise ValueError("campaign state changed during approval")
    if (
        tree_digest(roots[-1] / "frozen_experience") != history["tree_sha256"]
        or tree_digest(roots[-1] / "evidence") != history["evidence_tree_sha256"]
        or ContentRegistry._tree_digest_without_manifest(candidate) != history["tree_sha256"]
    ):
        raise ValueError("candidate content changed during approval")


def run_evolution_series(
    root: str | Path,
    *,
    registry: ContentRegistry,
    campaign_runner: Callable[[int, str | None, Path], CampaignState],
    gate_evaluator: Callable[[CampaignState], GateResult],
    approval_provider: Callable[[int, CampaignState, GateResult], str | None],
    max_generations: int = 3,
    max_historical_regression_fraction: float | None = None,
) -> EvolutionSeriesState:
    """Run sequential candidate generations with a fresh campaign and human approval per promotion.

    Each generation gets a unique campaign directory and the currently active version
    as its declared parent. A completed candidate is registered immutably even when
    its evaluation gate rejects it, preserving auditability. Only a passing gate
    plus a non-empty approval record can move the active pointer. The next generation
    starts only after that activation succeeds. There are no automatic retries.
    A configured historical limit also checks per-item R1 peaks since generation 1.
    Critical declines always block promotion when this additional check is enabled.
    """
    base = Path(root)
    if base.exists():
        raise ValueError("evolution series root already exists; automatic retry is forbidden")
    if not 1 <= max_generations <= 100:
        raise ValueError("max_generations must be between 1 and 100")
    if (
        not callable(campaign_runner)
        or not callable(gate_evaluator)
        or not callable(approval_provider)
    ):
        raise TypeError("campaign_runner, gate_evaluator, and approval_provider must be callable")

    limit = max_historical_regression_fraction
    if limit is not None and (type(limit) not in (int, float) or not 0 <= limit <= 1):
        raise ValueError("max_historical_regression_fraction must be in [0,1]")
    roots: list[Path] = []
    pins: list[str] = []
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
                raise ValueError(
                    "candidate parent_version does not match the active series version"
                )

            gate = gate_evaluator(campaign)
            if not isinstance(gate, GateResult):
                raise TypeError("gate_evaluator must return GateResult")
            history = None
            if limit is not None:
                roots.append(generation_root)
                history = _historical_gate(roots, pins, campaign, limit)
                record["historical_gate"] = history
                pins.append(history["state_sha256"])
            candidate_path = registry.register_proposal(generation_root / "frozen_experience")
            record.update(
                {
                    "campaign_status": campaign.status,
                    "paired_report": deepcopy(campaign.paired_report),
                    "candidate_path": str(candidate_path),
                    "candidate_version": proposal.get("version"),
                    "gate": asdict(gate),
                }
            )

            if not gate.passed or (history is not None and not history["passed"]):
                record["status"] = "rejected"
                rejected = "release" if not gate.passed else "historical"
                state.stopped_reason = f"generation_{index}_{rejected}_gate_rejected"
                state.status = "stopped"
                _persist(state_path, state)
                break

            if history is not None:
                # An approver can inspect both recorded verdicts before making a decision.
                _persist(state_path, state)
            approval = approval_provider(index, campaign, gate)
            if not isinstance(approval, str) or not approval.strip():
                record["status"] = "awaiting_human_approval"
                state.stopped_reason = f"generation_{index}_human_approval_missing"
                state.status = "stopped"
                _persist(state_path, state)
                break

            if history is not None:
                _verify_before_activation(roots, pins, candidate_path, history)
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
