"""Synthetic unit fixtures only. No provider access, evidence release or production approval."""

import argparse
import copy
import json
import shutil

import pytest
import test_experience_review

from outerloop import EvidenceSnapshot, SandboxResult, run_campaign
from outerloop.experiment_compare import (
    add_experiment_parser,
    compare_experiments,
    replicate_experiments,
    run_experiment,
)
from outerloop.identity import sha256_bytes, tree_digest
from outerloop.inspect_runtime import _experience_instructions
from outerloop.series_trends import analyze_series_trends

campaign = test_experience_review.campaign


def _cli(*args):
    parser = argparse.ArgumentParser()
    add_experiment_parser(parser.add_subparsers(dest="command"))
    return run_experiment(parser.parse_args(list(map(str, args))))


@pytest.fixture
def experiments(campaign, tmp_path):
    reports = []
    for label, score in (("left", 0.9), ("right", 0.4)):
        folder = tmp_path / label
        folder.mkdir()
        first = campaign(label + "-1", score=0.2)
        second = campaign(
            label + "-2",
            first.name,
            score=score,
            files={"experience/x.md": "PRIVATE"} if label == "left" else {},
        )
        first.rename(folder / "generation-001")
        second.rename(folder / "generation-002")
        reports.append(analyze_series_trends(sorted(folder.iterdir())))
    return reports


def test_cross_experiment_pairing_is_descriptive_and_follows_ids(experiments):
    a, b = experiments
    b["generations"][-1]["items"].reverse()
    before = copy.deepcopy(b)
    result = compare_experiments(a, b)
    assert result["analysis"] == "cross_experiment_descriptive"
    assert result["direction"] == "right-left"
    assert result["independent_replicates"] is False
    assert result["left"]["index"] == result["right"]["index"] == 2
    assert result["improved"] == result["regressed"] == result["critical_regressions"] == 1
    assert result["unchanged"] == 0 and result["n_pairs"] == 2
    assert result["asset_delta"] == -1 and result["context_delta_bytes"] < 0
    assert (
        result["mean_delta"] == result["baseline_delta"] == result["gain_delta"] == pytest.approx(0)
    )
    new, old = result["items"]
    assert old["critical"] and old["delta"] == pytest.approx(-0.5)
    assert (old["left"], old["right"]) == (0.9, 0.4)
    assert new["delta"] == pytest.approx(0.5) and not new["critical"]
    assert old["left_r0"] == old["right_r0"] == 0.5
    assert "PRIVATE" not in json.dumps(result)
    assert not {"p_value", "ci_lower", "passed"} & result.keys()
    assert b == before
    assert compare_experiments(b, a)["critical_regressions"] == 0


def test_different_selected_indices_and_critical_union(experiments):
    a, b = experiments
    b["generations"][0]["items"][1]["critical"] = False
    result = compare_experiments(a, b, left_index=2, right_index=1)
    assert result["left"]["version"] == "left-2"
    assert result["right"]["version"] == "right-1"
    assert result["critical_regressions"] == 1


def test_baseline_score_variation_is_disclosed(experiments):
    a, b = experiments
    g = b["generations"][-1]
    g["items"][0].update(r0=0.25, delta=0.35)
    g.update(r0_mean=0.375, mean_delta=0.125)
    result = compare_experiments(a, b)
    assert result["baseline_delta"] == pytest.approx(-0.125)
    assert result["gain_delta"] == pytest.approx(0.125)


@pytest.mark.parametrize(
    "field",
    [
        "task_fingerprint",
        "task_revision",
        "scorer_revision",
        "model_spec",
        "run_config_sha256",
    ],
)
def test_mismatched_provenance_rejected(experiments, field):
    a, b = experiments
    b["provenance"][field] = "0" * 64
    with pytest.raises(ValueError, match=field):
        compare_experiments(a, b)


@pytest.mark.parametrize(
    "change",
    [
        "baseline",
        "items",
        "critical",
        "bool",
        "nan",
        "session",
        "prior_session",
        "duplicate",
        "mean",
        "asset_count",
        "missing",
        "independent",
    ],
)
def test_incompatible_or_corrupt_comparisons_fail_closed(experiments, change):
    a, b = experiments
    g = b["generations"][-1]
    t = g["items"][0]
    if change == "baseline":
        g["r0_instructions_sha256"] = "c" * 64
    elif change == "items":
        t["item_id"] = "missing"
    elif change == "critical":
        t["critical"] = 1
    elif change == "bool":
        t["r1"] = False
    elif change == "nan":
        t["r0"] = float("nan")
    elif change == "session":
        g["r1_session_id"] = a["generations"][-1]["r1_session_id"]
    elif change == "prior_session":
        g["r0_session_id"] = a["generations"][0]["r1_session_id"]
    elif change == "duplicate":
        g["items"][1]["item_id"] = t["item_id"]
    elif change == "mean":
        g["r1_mean"] = 0.712
    elif change == "asset_count":
        g["asset_count"] = False
    elif change == "missing":
        del b["provenance"]["task_revision"]
    elif change == "independent":
        b["independent_replicates"] = True
    with pytest.raises(ValueError):
        compare_experiments(a, b)


@pytest.mark.parametrize("index", [0, 3, False, -1, 1.2])
def test_indices_are_one_based(experiments, index):
    with pytest.raises(ValueError):
        compare_experiments(*experiments, right_index=index)


def test_compare_cli_rechecks_sources_and_never_overwrites(tmp_path, experiments):
    before = tree_digest(tmp_path / "left")
    out = tmp_path / "reviews/a.json"
    args = [
        "experiment-compare",
        "--left",
        tmp_path / "left",
        "--right",
        tmp_path / "right",
        "--left-index",
        1,
        "--output",
    ]
    assert _cli(*args, out) == 0
    assert json.loads(out.read_bytes()) == compare_experiments(*experiments, left_index=1)
    assert _cli(*args, out) == 3
    assert _cli(*args, tmp_path / "left/x") == 3
    assert tree_digest(tmp_path / "left") == before
    evidence = tmp_path / "right/generation-002/evidence/trace.txt"
    evidence.chmod(0o600)
    evidence.write_bytes(b"changed")
    assert _cli(*args, tmp_path / "forbidden.json") == 3
    assert not (tmp_path / "forbidden.json").exists()


@pytest.fixture
def study(tmp_path, campaign):
    # A predeclared fixed package is used by each independent test run. The
    # operator declaration is exercised here with invented data and no model.
    frozen = campaign("pilot") / "frozen_experience"
    context = sha256_bytes(_experience_instructions(frozen).encode())
    provenance = {
        "task_fingerprint": "c" * 64,
        "task_revision": "t",
        "scorer_revision": "s",
        "model_spec": "provider/example",
        "run_config_sha256": "f" * 64,
    }
    protocol = {
        "schema_version": 1,
        "protocol_id": "study-a",
        "design": "independent_real_runs",
        "series_ids": ["a", "b", "c"],
        "provenance": provenance,
        "tree_sha256": tree_digest(frozen),
        "context_sha256": context,
        "r0_instructions_sha256": "a" * 64,
        "items": {"u": True, "v": False},
    }

    def evidence(source, dest, r0):
        snapshot = EvidenceSnapshot(source, dest)
        snapshot.add_text("sample.txt", "observed")
        return snapshot.freeze(source_run_id=r0.session_id, task_revision="t", gold_excluded=True)

    def fixed(source, dest):
        shutil.copytree(frozen, dest)
        return SandboxResult(
            image="sha256:" + "e" * 64,
            exit_code=0,
            timed_out=False,
            stdout="",
            stderr="",
            evidence_tree_sha256=tree_digest(source),
            duration_seconds=0.01,
        )

    def result(score, digest):
        return provenance | {
            "instructions_sha256": digest,
            "items": [
                {"item_id": key, "score": score, "critical": critical}
                for key, critical in protocol["items"].items()
            ],
        }

    paths = [tmp_path / name for name in protocol["series_ids"]]
    for i, path in enumerate(paths):
        run_campaign(
            path / "generation-001",
            source_run=tmp_path,
            evidence_builder=evidence,
            researcher=fixed,
            r0_runner=lambda *_: result(0.25, "a" * 64),
            r1_runner=lambda *_, i=i: result(0.5 + i / 8, context),
        )
    return paths, protocol


def _replicate(paths, protocol):
    raw = json.dumps(protocol).encode()
    return replicate_experiments(paths, protocol=raw, expected_protocol_sha256=sha256_bytes(raw))


def test_campaigns_are_the_unit_and_predeclared_order_is_preserved(study):
    paths, protocol = study
    report = _replicate(paths[::-1], protocol)
    assert report == _replicate(paths, protocol)
    assert report["analysis"] == "declared_independent_campaigns"
    assert report["replication"]["campaign_deltas"] == [0.25, 0.375, 0.5]
    assert report["replication"]["n_campaigns"] == 3
    assert report["replication"]["mean_campaign_delta"] == 0.375
    assert report["replication"]["ci_lower"] > 0
    assert len(report["campaigns"]) == 3 and report["n_pairs"] == 2
    assert "passed" not in report
    assert "observed" not in json.dumps(report)


@pytest.mark.parametrize(
    "change",
    [
        "selection",
        "duplicate",
        "pin",
        "undeclared",
        "design",
        "hash",
        "mock",
        "items",
        "boolean",
        "task",
        "session",
        "baseline",
        "critical",
        "digest",
    ],
)
def test_replicate_rejects_invalid_design_or_changed_series(study, change):
    paths, protocol = study
    if change == "selection":
        paths.pop()
    if change == "duplicate":
        paths.append(paths[0])
    if change == "pin":
        with pytest.raises(ValueError):
            replicate_experiments(
                paths, protocol=json.dumps(protocol).encode(), expected_protocol_sha256="0" * 64
            )
        return
    if change == "undeclared":
        protocol["series_ids"][0] = "another"
    if change == "design":
        protocol["design"] = "sequential"
    if change == "hash":
        protocol["tree_sha256"] = "a" * 64
    if change == "items":
        protocol["items"]["u"] = False
    if change == "boolean":
        protocol["items"]["u"] = 1
    if change == "digest":
        protocol["context_sha256"] = "a" * 64
    if change in ("mock", "session", "critical", "baseline", "task"):
        states = [path / "generation-001/campaign-state.json" for path in paths]
        first = json.loads(states[0].read_bytes())
        for i, path in enumerate(states):
            record = json.loads(path.read_bytes())
            if change == "mock":
                for arm in ("r0", "r1"):
                    record[arm]["model_spec"] = "mockllm/outerloop-demo"
                protocol["provenance"]["model_spec"] = record["r1"]["model_spec"]
            if i == 2:
                if change == "session":
                    record["r1"]["session_id"] = first["r0"]["session_id"]
                if change == "baseline":
                    record["r0"]["instructions_sha256"] = "b" * 64
                if change == "critical":
                    record["paired_report"]["per_item"][1]["critical"] = True
                if change == "task":
                    for arm in ("r0", "r1"):
                        record[arm]["task_revision"] = "other"
            path.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        _replicate(paths, protocol)


def test_replicate_cli_and_tamper(study, tmp_path):
    paths, protocol = study
    _file = tmp_path / "protocol.json"
    _file.write_text(json.dumps(protocol))
    args = [
        "experiment-replicate",
        "--series",
        *paths,
        "--protocol",
        _file,
        "--expected-protocol-sha256",
        sha256_bytes(_file.read_bytes()),
        "--output",
    ]
    out = tmp_path / "result.json"
    assert _cli(*args, out) == 0
    assert json.loads(out.read_bytes()) == _replicate(paths, protocol)
    assert _cli(*args, out) == 3
    (paths[0] / "generation-001/evidence").chmod(0o700)
    (paths[0] / "generation-001/evidence/extra.md").write_text("injected")
    assert _cli(*args, tmp_path / "other.json") == 3


def test_cli_refuses_substituted_historical_record(tmp_path, experiments):
    target = tmp_path / "left/series-state.json"
    target.write_text(json.dumps({"generations": [{"historical_gate": {}}, {}]}))
    out = tmp_path / "out.json"
    assert (
        _cli(
            "experiment-compare",
            "--left",
            tmp_path / "left",
            "--right",
            tmp_path / "right",
            "--output",
            out,
        )
        == 3
    )
    assert not out.exists()


def test_later_generations_do_not_count_toward_replication(study):
    paths, protocol = study
    expected = _replicate(paths, protocol)
    for path in paths:
        # Ignoring an extra generation avoids post-hoc selection.
        (path / "generation-002").mkdir()
    assert _replicate(paths, protocol) == expected


def test_mixed_models_do_not_count_toward_replication(study):
    paths, protocol = study
    file = paths[0] / "generation-001/campaign-state.json"
    state = json.loads(file.read_bytes())
    for arm in ("r0", "r1"):
        state[arm]["model_spec"] = "mockllm/model"
    file.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="preregistered inputs"):
        _replicate(paths, protocol)


def test_protocol_has_no_generation_selector(study):
    paths, protocol = study
    protocol["generation_index"] = 2
    with pytest.raises(ValueError, match="protocol"):
        _replicate(paths, protocol)
