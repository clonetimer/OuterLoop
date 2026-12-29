"""Exercise real one-shot campaign records, frozen proposals and registry activation."""

import json

import pytest

from outerloop import (
    ContentRegistry,
    EvidenceSnapshot,
    GateResult,
    SandboxResult,
    run_campaign,
    run_evolution_series,
)
from outerloop.identity import sha256_bytes, tree_digest
from outerloop.inspect_evolution import run_evolution
from outerloop.inspect_runtime import _experience_instructions
from outerloop.series_trends import analyze_series_trends


@pytest.fixture
def series(tmp_path, monkeypatch):
    registry = ContentRegistry(tmp_path / "registry")
    approvals, runs = [], []

    def invoke(scores, limit, *, critical=(), mutate=None, approve=None, gate=True):
        def campaign(index, parent, root):
            runs.append(index)
            assets = [
                {
                    "asset_id": "root",
                    "kind": "instructions",
                    "applicability": "general",
                    "content": f"Instructions v{index}",
                    "path": "AGENTS.md",
                }
            ]
            monkeypatch.setattr(
                "outerloop.inspect_evolution._relay_generator",
                lambda *_: lambda prompt: json.dumps({"assets": assets}),
            )

            def evidence(source, dest, arm):
                snapshot = EvidenceSnapshot(source, dest)
                snapshot.add_text("trace.txt", "approved example")
                return snapshot.freeze(
                    source_run_id=arm.session_id,
                    task_revision="r",
                    gold_excluded=True,
                )

            def researcher(source, output):
                run_evolution(
                    model_name="mockllm/example",
                    proposal_id=f"prop-{index}",
                    version=f"v{index}",
                    evidence_dir=source,
                    output_dir=output,
                    parent_version=parent,
                )
                return SandboxResult(
                    "sha256:" + "a" * 64, 0, False, "", "", tree_digest(source), 0.1
                )

            def result(values, text):
                return {
                    "model_spec": "mockllm/example",
                    "task_revision": "r",
                    "scorer_revision": "s",
                    "run_config_sha256": "a" * 64,
                    "task_fingerprint": "fingerprint",
                    "instructions_sha256": sha256_bytes(text.encode()),
                    "items": [
                        {
                            "item_id": str(i),
                            "score": score,
                            "critical": i == 0 and index in critical,
                        }
                        for i, score in enumerate(values)
                    ],
                }

            live = run_campaign(
                root,
                source_run=tmp_path,
                r0_runner=lambda *_: result([0.1, 0.1], "baseline"),
                evidence_builder=evidence,
                researcher=researcher,
                r1_runner=lambda session, folder, out: result(
                    scores[index - 1],
                    _experience_instructions(folder),
                ),
            )
            if mutate:
                mutate(index, root, live)
            return live

        def review(index, live, gate):
            approvals.append(index)
            if approve:
                approve(index, live)
            return f"test-approval-{index}"

        return run_evolution_series(
            tmp_path / "series",
            registry=registry,
            campaign_runner=campaign,
            gate_evaluator=lambda _: GateResult(gate, () if gate else ("denied",)),
            approval_provider=review,
            max_generations=len(scores),
            max_historical_regression_fraction=limit,
        )

    return invoke, registry, approvals, runs


def test_peak_regression_blocks_even_with_no_new_parent_decline(series, tmp_path):
    invoke, registry, approvals, runs = series
    # Either one of two ordinary regressions is within budget. By v3 both tasks
    # are below separate earlier peaks. Only the second task declined since v2.
    scores = [(1, 0.5), (0.5, 1), (0.75, 0.75), (1, 1)]
    state = invoke(scores, 0.5)
    assert state.stopped_reason == "generation_3_historical_gate_rejected"
    assert runs == [1, 2, 3] and approvals == [1, 2]
    assert registry.active_version == "v2" and (registry.versions / "v3").is_dir()
    assert state.generations[0]["historical_gate"]["prior_generations"] == 0
    assert state.generations[1]["historical_gate"]["regression_fraction"] == 0.5
    rejected = state.generations[-1]
    assert rejected["gate"]["passed"] and rejected["status"] == "rejected"
    history = rejected["historical_gate"]
    assert history["reasons"] == ["historical_regression_fraction_exceeded"]
    assert history["regression_fraction"] == 1 and history["regressed"] == 2
    assert [d["best_version"] for d in history["declines"]] == ["v1", "v2"]
    root = tmp_path / "series"
    retained = json.loads((root / "series-state.json").read_bytes())
    assert retained["generations"][-1]["historical_gate"] == history
    latest = analyze_series_trends(sorted(root.glob("generation-*")))["generations"][-1]
    assert latest["regressed_vs_parent"] == 1
    assert latest["regressed_vs_best"] == history["regressed"]


@pytest.mark.parametrize("critical", [(1,), (2,), (3,)])
def test_critical_marker_is_cumulative_even_at_fraction_one(series, critical):
    invoke, registry, reviews, runs = series
    state = invoke([(1, 0.5), (1, 1), (0.9, 1)], 1, critical=critical)
    assert registry.active_version == "v2" and reviews == [1, 2] and runs == [1, 2, 3]
    history = state.generations[-1]["historical_gate"]
    assert history["reasons"] == ["historical_critical_regression"]
    assert history["critical_regressions"] == 1
    assert history["declines"][0]["best_version"] == "v1"


def test_zero_limit_and_ordinary_gate_remain_separate(series):
    invoke, registry, approvals, _ = series
    state = invoke([(0.75, 0.75)], 0, gate=False)
    assert state.generations[0]["historical_gate"]["passed"]
    assert state.stopped_reason == "generation_1_release_gate_rejected"
    assert not approvals and registry.active_version is None


def test_disabled_check_preserves_legacy_contract(series):
    invoke, registry, approvals, _ = series
    state = invoke([(1, 1), (0, 0)], None, critical=(1,))
    assert registry.active_version == "v2" and approvals == [1, 2]
    assert all("historical_gate" not in entry for entry in state.generations)


@pytest.mark.parametrize("limit", [True, float("nan"), float("inf"), -0.1, 1.1, "1"])
def test_invalid_limit_spends_no_budget(series, limit, tmp_path):
    invoke, registry, approvals, runs = series
    with pytest.raises(ValueError, match="max_historical_regression_fraction"):
        invoke([(1, 1)], limit)
    assert not (tmp_path / "series").exists()
    assert not runs and not approvals and registry.active_version is None


@pytest.mark.parametrize("case", ["missing", "live", "scores", "evidence", "history"])
def test_saved_and_live_records_must_match_before_review(series, tmp_path, case):
    invoke, registry, approvals, runs = series

    def mutate(index, root, live):
        if case == "history":
            if index == 2:
                file = root.parent / "generation-001/campaign-state.json"
                file.write_bytes(file.read_bytes() + b" ")
        elif case == "missing":
            (root / "campaign-state.json").unlink()
        elif case == "live":
            live.r1.session_id = "replaced"
        elif case == "scores":
            live.r1.items[0]["score"] = 0.2
        else:
            file = root / "evidence/trace.txt"
            file.chmod(0o644)
            file.write_text("changed")

    with pytest.raises(ValueError):
        invoke([(0.75, 0.25), (0.75, 0.5)], 0, mutate=mutate)
    assert approvals == ([1] if case == "history" else [])
    assert registry.active_version == ("v1" if case == "history" else None)
    state = json.loads((tmp_path / "series/series-state.json").read_bytes())
    assert state["status"] == "failed" and len(runs) == len(approvals) + 1


def test_state_replacement_during_approval_cannot_activate(series, tmp_path):
    invoke, registry, approvals, _ = series

    def approve(index, live):
        saved = tmp_path / "series/generation-001/campaign-state.json"
        saved.write_bytes(saved.read_bytes() + b" ")

    with pytest.raises(ValueError, match="changed during approval"):
        invoke([(1, 1)], 0, approve=approve)
    assert approvals == [1] and registry.active_version is None


def test_approval_can_read_both_verdicts_before_decision(series, tmp_path):
    invoke, registry, approvals, _ = series

    def approve(index, live):
        saved = json.loads((tmp_path / "series/series-state.json").read_bytes())
        assert saved["generations"][-1]["historical_gate"]["passed"]
        assert saved["generations"][-1]["gate"]["passed"]

    state = invoke([(0.25, 0.5), (0.75, 0.75)], 0, approve=approve)
    assert state.status == "completed" and registry.active_version == "v2"
    assert approvals == [1, 2]
