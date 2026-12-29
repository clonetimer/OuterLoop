import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pytest
import test_experience_review

from outerloop.cli import main
from outerloop.identity import tree_digest
from outerloop.paired import compare_rows
from outerloop.series_trends import (
    add_series_trends_parser,
    analyze_series_trends,
    run_series_trends,
)

# Use the existing offline campaign builder to exercise the full state and receipt format.
campaign = test_experience_review.campaign


def _edit(root, fn):
    path = root / "campaign-state.json"
    state = json.loads(path.read_bytes())
    fn(state)
    path.write_text(json.dumps(state), encoding="utf-8")


def _replace_scores(state):
    baseline = [{"item_id": "new", "score": 0.25}, {"item_id": "old", "score": 0.5}]
    latest = [{"item_id": "old", "score": 0.75}, {"item_id": "new", "score": 0.5}]
    state["paired_report"] = asdict(compare_rows(latest, baseline))
    state["r0"]["instructions_sha256"] = "3" * 64


def test_series_distinguishes_local_improvement_from_long_term_loss(campaign):
    roots = [
        campaign("v1", score=1.0),
        campaign("v2", "v1", score=0.5, files={"experience/x.md": "avoid leaking this"}),
        campaign("v3", "v2", score=0.75),
    ]
    _edit(roots[2], _replace_scores)
    original = [tree_digest(root) for root in roots]
    report = analyze_series_trends(roots)
    assert report == analyze_series_trends(roots)
    assert report["analysis"] == "sequential_descriptive"
    assert report["independent_replicates"] is False
    assert (report["n_generations"], report["n_pairs"]) == (3, 2)
    assert report["provenance"]["model_spec"] == "mockllm/offline"
    assert "avoid leaking this" not in json.dumps(report)
    first, second, third = report["generations"]
    assert first["index"] == 1 and third["index"] == 3
    for key in (
        "delta_vs_parent",
        "regressed_vs_parent",
        "critical_regressions_vs_parent",
        "context_delta_bytes",
        "baseline_changed",
    ):
        assert first[key] is None
    assert first["delta_vs_first"] == first["delta_vs_best"] == 0
    assert second["context_delta_bytes"] == second["context_bytes"] - first["context_bytes"] > 0
    assert third["context_delta_bytes"] < 0 and third["asset_count"] == 1
    assert third["baseline_changed"] and not second["baseline_changed"]
    assert third["r0_mean"] == 0.375
    assert third["r1_mean"] == 0.625
    assert third["mean_delta"] == 0.25
    assert third["delta_vs_parent"] == third["delta_vs_first"] == 0.125
    assert third["regressed"] == third["regressed_vs_parent"] == 0
    assert third["regressed_vs_best"] == third["critical_regressions_vs_best"] == 1
    assert third["delta_vs_best"] == -0.125
    new, old = third["items"]
    assert old["item_id"] == "old" and old["critical"]
    assert old["critical_in_generation"] is False
    assert old["delta_vs_parent"] == 0.25 and old["delta_vs_best"] == -0.25
    assert old["best_version"] == "v1"
    assert new["best_version"] == "v2" and new["best_score"] == 0.5
    assert first["items"][0]["best_version"] == "v1"
    assert report["generations"][:2] == analyze_series_trends(roots[:2])["generations"]
    assert [tree_digest(root) for root in roots] == original


def test_chain_may_start_at_later_generation_and_tracks_every_previous_peak(campaign):
    roots = [
        campaign("v5", "v4", score=0.25),
        campaign("v6", "v5", score=1),
        campaign("v7", "v6", score=0.5),
    ]
    first, middle, latest = analyze_series_trends(roots)["generations"]
    assert first["parent_version"] == "v4" and first["delta_vs_parent"] is None
    assert latest["critical_regressions_vs_parent"] == 1
    assert latest["critical_regressions_vs_first"] == 0
    assert latest["regressed_vs_best"] == 2
    assert latest["delta_vs_best"] == -0.375
    assert latest["critical_regressions_vs_best"] == 1
    assert [row["best_version"] for row in latest["items"]] == ["v5", "v6"]
    assert middle["regressed_vs_best"] == 1
    assert all(row["r0_mean"] == row["r1_mean"] == 0.5 for row in (first, middle, latest))


@pytest.mark.parametrize(
    "corruption",
    [
        "r0_hash",
        "evidence",
        "session",
        "config",
        "missing",
        "summary",
        "typed",
        "ids",
        "duplicate",
    ],
)
def test_corrupted_series_cannot_be_reported(campaign, corruption):
    first = campaign("v1")
    second = campaign("v2", "v1")

    def tamper(state):
        if corruption == "r0_hash":
            state["r0"]["instructions_sha256"] = None
        elif corruption == "evidence":
            state["evidence_receipt"]["tree_sha256"] = "9" * 64
        elif corruption == "session":
            state["r1"]["session_id"] = json.loads((first / "campaign-state.json").read_bytes())[
                "r0"
            ]["session_id"]
        elif corruption == "config":
            state["r0"]["run_config_sha256"] = state["r1"]["run_config_sha256"] = "9" * 64
        elif corruption == "missing":
            state["paired_report"]["per_item"].pop()
        elif corruption == "summary":
            state["paired_report"]["mean_delta"] = 0.99
        elif corruption == "typed":
            state["paired_report"]["mean_delta"] = False
        elif corruption == "ids":
            state["paired_report"]["per_item"][0]["item_id"] = "another"

    if corruption == "duplicate":
        path = second / "campaign-state.json"
        path.write_bytes(b'{"status":"failed",' + path.read_bytes()[1:])
    else:
        _edit(second, tamper)
    with pytest.raises((ValueError, TypeError)):
        analyze_series_trends([first, second])


def test_invalid_or_unrelated_histories_are_rejected(campaign):
    first = campaign("v1")
    second = campaign("v2", "v1", model="mockllm/different")
    with pytest.raises(ValueError, match="two generations"):
        analyze_series_trends([first])
    with pytest.raises(ValueError, match="model_spec"):
        analyze_series_trends([first, second])
    with pytest.raises(ValueError, match="parent_version"):
        analyze_series_trends([second, first])


def test_reports_protect_each_other_and_frozen_inputs(campaign, tmp_path):
    roots = [campaign("v1"), campaign("v2", "v1", score=0.2)]
    parser = argparse.ArgumentParser()
    cmd = add_series_trends_parser(parser.add_subparsers())
    cmd.add_argument("--html", type=Path)
    out, html = tmp_path / "summary.json", tmp_path / "summary.html"

    def invoke(json_path, html_path):
        args = parser.parse_args(
            [
                "series-trends",
                "--campaigns",
                *map(str, roots),
                "--output",
                str(json_path),
                "--html",
                str(html_path),
            ]
        )
        return run_series_trends(args, render_html=lambda report: str(report["n_pairs"]))

    assert invoke(out, out) == 3
    assert invoke(out, roots[1] / "report.html") == 3
    assert invoke(out, out / "nested") == 3
    html.write_text("retain")
    assert invoke(out, html) == 3
    assert html.read_text() == "retain" and not out.exists()
    html.unlink()
    assert invoke(out, html) == 0
    assert html.read_text() == "2"
    assert json.loads(out.read_bytes()) == analyze_series_trends(roots)


def test_cli_json_only_is_descriptive_even_on_regression(campaign, tmp_path, monkeypatch):
    first = campaign("v1")
    second = campaign("v2", "v1", score=0.25)
    output = tmp_path / "series.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "outerloop",
            "series-trends",
            "--campaigns",
            str(first),
            str(second),
            "--output",
            str(output),
        ],
    )
    assert main() == 0
    assert json.loads(output.read_bytes())["generations"][1]["critical_regressions_vs_best"] == 1
    assert main() == 3
