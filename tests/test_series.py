import hashlib
import json

import pytest

from outerloop import AssetKind, ContentAsset, ContentRegistry, GateResult
from outerloop.campaign import CampaignState
from outerloop.series import run_evolution_series


def _campaign_package(root, version, parent_version):
    package = root / "frozen_experience"
    package.mkdir(parents=True)
    text = f"Generation {version} instructions."
    (package / "AGENTS.md").write_text(text, encoding="utf-8")
    asset = ContentAsset(
        asset_id=f"instructions-{version}",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version=version,
        source="offline-series-test",
        applicability="general",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
    )
    metadata = package / "metadata"
    metadata.mkdir()
    (metadata / "proposal.json").write_text(
        json.dumps({
            "status": "candidate_not_approved",
            "version": version,
            "parent_version": parent_version,
            "assets": [{
                "asset_id": asset.asset_id,
                "kind": asset.kind.value,
                "path": asset.path,
                "version": asset.version,
                "source": asset.source,
                "applicability": asset.applicability,
                "sha256": asset.sha256,
            }],
        }),
        encoding="utf-8",
    )
    return CampaignState(
        status="completed",
        collection={"completed": True},
        frozen={"tree_sha256": "frozen"},
        paired_report={"n_pairs": 30, "mean_delta": 0.1},
    )


def test_series_promotes_each_generation_only_after_gate_and_approval(tmp_path):
    registry = ContentRegistry(tmp_path / "registry")
    seen_parents = []

    def campaign_runner(index, parent, generation_root):
        seen_parents.append(parent)
        return _campaign_package(
            generation_root,
            f"1.0.{index}",
            parent,
        )

    state = run_evolution_series(
        tmp_path / "series",
        registry=registry,
        campaign_runner=campaign_runner,
        gate_evaluator=lambda _: GateResult(True, ()),
        approval_provider=lambda index, _campaign, _gate: f"approval-{index}",
        max_generations=2,
    )

    assert state.status == "completed"
    assert [row["status"] for row in state.generations] == ["promoted", "promoted"]
    assert seen_parents == [None, "1.0.1"]
    assert registry.active_version == "1.0.2"
    assert state.active_version == "1.0.2"
    assert len((registry.root / "activation-history.jsonl").read_text().splitlines()) == 2


def test_series_stops_after_gate_rejection_and_keeps_candidate_inactive(tmp_path):
    registry = ContentRegistry(tmp_path / "registry")
    calls = []

    def campaign_runner(index, parent, generation_root):
        calls.append(index)
        return _campaign_package(generation_root, f"2.0.{index}", parent)

    state = run_evolution_series(
        tmp_path / "series",
        registry=registry,
        campaign_runner=campaign_runner,
        gate_evaluator=lambda _: GateResult(False, ("critical_regression",)),
        approval_provider=lambda *_: "must-not-be-called",
        max_generations=3,
    )

    assert state.status == "stopped"
    assert state.stopped_reason == "generation_1_release_gate_rejected"
    assert calls == [1]
    assert registry.active_version is None
    assert state.generations[0]["status"] == "rejected"
    assert (registry.versions / "2.0.1").is_dir()


def test_series_stops_without_human_approval_and_never_activates(tmp_path):
    registry = ContentRegistry(tmp_path / "registry")
    state = run_evolution_series(
        tmp_path / "series",
        registry=registry,
        campaign_runner=lambda index, parent, root: _campaign_package(
            root, "3.0.1", parent
        ),
        gate_evaluator=lambda _: GateResult(True, ()),
        approval_provider=lambda *_: None,
        max_generations=2,
    )

    assert state.status == "stopped"
    assert state.stopped_reason == "generation_1_human_approval_missing"
    assert state.generations[0]["status"] == "awaiting_human_approval"
    assert registry.active_version is None


def test_series_rejects_candidate_with_wrong_parent_version(tmp_path):
    registry = ContentRegistry(tmp_path / "registry")

    def campaign_runner(index, parent, generation_root):
        return _campaign_package(generation_root, "4.0.1", "unexpected-parent")

    with pytest.raises(ValueError, match="parent_version does not match"):
        run_evolution_series(
            tmp_path / "series",
            registry=registry,
            campaign_runner=campaign_runner,
            gate_evaluator=lambda _: GateResult(True, ()),
            approval_provider=lambda *_: "approval",
            max_generations=1,
        )
    state = json.loads((tmp_path / "series/series-state.json").read_text())
    assert state["status"] == "failed"
    assert state["generations"][0]["status"] == "failed"


def test_series_refuses_reusing_root_and_invalid_generation_budget(tmp_path):
    registry = ContentRegistry(tmp_path / "registry")
    root = tmp_path / "series"
    root.mkdir()
    with pytest.raises(ValueError, match="automatic retry is forbidden"):
        run_evolution_series(
            root,
            registry=registry,
            campaign_runner=lambda *_: CampaignState(),
            gate_evaluator=lambda _: GateResult(True, ()),
            approval_provider=lambda *_: "approval",
        )
    with pytest.raises(ValueError, match="between 1 and 100"):
        run_evolution_series(
            tmp_path / "another-series",
            registry=registry,
            campaign_runner=lambda *_: CampaignState(),
            gate_evaluator=lambda _: GateResult(True, ()),
            approval_provider=lambda *_: "approval",
            max_generations=0,
        )
