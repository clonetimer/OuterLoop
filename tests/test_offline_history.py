"""Run the complete synthetic example once and review its retained artifacts."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from outerloop.evidence import load_evidence_snapshot
from outerloop.identity import sha256_bytes, tree_digest
from outerloop.inspect_runtime import _experience_instructions
from outerloop.series_trends import analyze_series_trends

SCRIPT = Path(__file__).resolve().parents[1] / "examples/offline_history.py"


def _run(output):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(output)],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("synthetic") / "history"
    result = _run(root)
    assert result.returncode == 0, result.stderr
    assert "synthetic_only active=v5 reason=generation_6_historical_gate_rejected" in result.stdout
    return root


def test_average_improvement_does_not_authorize_a_critical_historical_regression(demo):
    series = demo / "series"
    roots = sorted(series.glob("generation-*"))
    assert [r.name for r in roots] == [f"generation-{i:03d}" for i in range(1, 7)]
    trend = analyze_series_trends(roots)
    assert trend["provenance"]["model_spec"] == "mockllm/outerloop-demo"
    assert trend["n_pairs"] == 30
    rows = trend["generations"]
    assert [row["version"] for row in rows] == [f"v{i}" for i in range(1, 7)]
    assert all(row["r0_mean"] == pytest.approx(0.60) for row in rows)
    assert all(rows[i]["r1_mean"] > rows[i - 1]["r1_mean"] for i in range(1, 6))
    assert rows[-1]["r1_mean"] == pytest.approx(0.85, abs=0.01)
    assert rows[-1]["regressed"] == 0
    assert rows[-1]["regressed_vs_best"] == 2
    assert rows[-1]["critical_regressions_vs_best"] == 1
    state = json.loads((series / "series-state.json").read_bytes())
    assert state["status"] == "stopped" and state["active_version"] == "v5"
    records = state["generations"]
    assert [row["status"] for row in records] == ["promoted"] * 5 + ["rejected"]
    assert all(row["gate"]["passed"] for row in records)
    assert all(row["historical_gate"]["passed"] for row in records[:-1])
    gate = records[-1]["historical_gate"]
    assert gate["reasons"] == ["historical_critical_regression"]
    assert gate["regression_fraction"] == pytest.approx(2 / 30)
    assert gate["max_historical_regression_fraction"] == 0.25
    assert {
        item["item_id"]: (item["critical"], item["best_version"], item["best_score"], item["r1"])
        for item in gate["declines"]
    } == {
        "飞轮力矩衰减": (True, "v5", 0.92, 0.72),
        "载荷温度偏差": (False, "v5", 0.88, 0.76),
    }
    registry = demo / "synthetic-registry"
    history = (registry / "activation-history.jsonl").read_bytes().splitlines()
    assert [json.loads(line)["approval"] for line in history] == [
        f"synthetic-fixture-only-v{i}" for i in range(1, 6)
    ]
    assert (registry / "versions/v6/content-manifest.json").is_file()
    assert json.loads((registry / "active.json").read_bytes())["version"] == "v5"


def test_proposal_input_uses_compacted_parent_and_rechecks_frozen_byte_budget(demo):
    roots = sorted((demo / "series").glob("generation-*"))
    sizes = []
    for i, root in enumerate(roots, start=1):
        state = json.loads((root / "campaign-state.json").read_bytes())
        checks = state["frozen"]
        rendered = _experience_instructions(root / "frozen_experience").encode()
        assert checks["context_bytes"] == len(rendered) <= checks["max_context_bytes"]
        sizes.append(len(rendered))
        assert (
            state["r1"]["instructions_sha256"] == checks["context_sha256"] == sha256_bytes(rendered)
        )
        _, files, digest = load_evidence_snapshot(root / "evidence", require_gold_excluded=True)
        assert digest == state["collection"]["evidence_tree_sha256"]
        if i == 1:
            assert set(files) == {"trace.txt"}
            continue
        draft = demo / "compositions" / f"for-v{i}"
        plan = json.loads((draft / "plan.json").read_bytes())
        assert plan["parent_version"] == f"v{i - 1}"
        assert set(files) == {"trace.txt"} | {f"current_content/{p}" for p in plan["retained"]}
        assert all(
            sha256_bytes(files[f"current_content/{p}"].encode()) == asset["sha256"]
            for p, asset in plan["retained"].items()
        )
        if i == 4:
            assert plan["omitted"] == [
                {
                    "reason": "duplicate",
                    "path": "experience/repeated.md",
                    "kept": "experience/lesson-2.md",
                }
            ]
            assert (roots[2] / "frozen_experience/experience/repeated.md").is_file()
            assert not (root / "frozen_experience/experience/repeated.md").exists()
    assert len(set(sizes)) >= 5


def test_no_retry_and_no_external_registry(demo, tmp_path):
    digest = tree_digest(demo)
    assert _run(demo).returncode == 3
    alias = tmp_path / "existing"
    alias.symlink_to(demo, target_is_directory=True)
    assert _run(alias).returncode == 3
    assert tree_digest(demo) == digest


def test_report_replays_series_decisions_without_publishing_approval(demo):
    roots = sorted((demo / "series").glob("generation-*"))
    state = demo / "series/series-state.json"
    report = analyze_series_trends(roots, series_state=state)
    assert report["series"]["active_version"] == "v5"
    assert report["series"]["state_sha256"] == sha256_bytes(state.read_bytes())
    assert report["generations"][-2]["decision"]["status"] == "promoted"
    final = report["generations"][-1]["decision"]
    assert final["status"] == "rejected" and final["release_gate_passed"]
    assert final["historical_reasons"] == ["historical_critical_regression"]
    assert final["max_historical_regression_fraction"] == 0.25
    assert "synthetic-fixture-only" not in json.dumps(report)
    assert "synthetic-registry" not in json.dumps(report)
    assert "series" not in analyze_series_trends(roots)


@pytest.mark.parametrize("change", ["active", "digest", "reason", "score", "activation", "limit"])
def test_report_refuses_inconsistent_decisions(demo, tmp_path, change):
    roots = sorted((demo / "series").glob("generation-*"))
    state = json.loads((demo / "series/series-state.json").read_bytes())
    last = state["generations"][-1]
    if change == "active":
        state["active_version"] = "v6"
    if change == "digest":
        last["historical_gate"]["tree_sha256"] = "a" * 64
    if change == "reason":
        last["historical_gate"]["reasons"] = []
    if change == "score":
        last["paired_report"]["per_item"][0]["with"] = 0.001
    if change == "activation":
        state["generations"][0]["activation"]["version"] = "v6"
    if change == "limit":
        last["historical_gate"]["max_historical_regression_fraction"] = 0.99
    copy = tmp_path / "modified.json"
    copy.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(ValueError):
        analyze_series_trends(roots, series_state=copy)
