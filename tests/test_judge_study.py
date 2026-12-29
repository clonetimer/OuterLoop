import hashlib
import json
from pathlib import Path

import pytest

from outerloop.cli import main
from outerloop.judge_study import analyze_judge_study

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "judge_study.json"


@pytest.fixture
def study():
    return json.loads(EXAMPLE.read_bytes())


def test_group_bias_can_cancel_in_the_pool(study):
    report = analyze_judge_study(study)
    assert report["data_kind"] == "synthetic"
    assert report["overall"]["agreement"]["n_anchors"] == 6
    pooled = report["overall"]["vs_gold"]["mock-a/v1"]
    assert pooled["mean_bias_vs_gold"] == pytest.approx(0)
    assert pooled["mae"] == pytest.approx(0.1)
    for label, bias in (("grounding", 0.1), ("reasoning", -0.1)):
        group = report["by_group"][label]
        assert group["agreement"]["n_anchors"] == 3
        assert group["agreement"]["icc_2_1"] < 1
        assert group["vs_gold"]["mock-a/v1"]["mean_bias_vs_gold"] == pytest.approx(bias)
        assert group["vs_gold"]["mock-a/v1"]["rmse"] == pytest.approx(0.1)
    assert "passed" not in report


def test_high_agreement_does_not_imply_accuracy(study):
    for run in study["runs"].values():
        run["anchor_scores"] = {k: v + 0.1 for k, v in study["gold_scores"].items()}
    overall = analyze_judge_study(study)["overall"]
    assert overall["agreement"]["icc_2_1"] == pytest.approx(1)
    assert all(model["mae"] == pytest.approx(0.1) for model in overall["vs_gold"].values())


def test_paired_model_contrast_uses_common_anchors_and_seed(study):
    # Nonconstant absolute errors on both sides, with a constant paired difference.
    for model, offset in (("mock-a/v1", 0.1), ("mock-b/v1", 0)):
        study["runs"][model]["anchor_scores"] = {
            a: g + (0.05 if a.endswith("1") else 0) + offset
            for a, g in study["gold_scores"].items()
        }
    first = analyze_judge_study(study, bootstrap_resamples=200, seed=41)
    study["runs"] = dict(reversed(list(study["runs"].items())))
    assert first == analyze_judge_study(study, bootstrap_resamples=200, seed=41)
    for subset in [first["overall"], *first["by_group"].values()]:
        pairs = subset["agreement"]["pairwise"]
        assert len(pairs) == 3
        assert (pairs[0]["judge_a"], pairs[0]["judge_b"]) == ("mock-a/v1", "mock-b/v1")
        assert pairs[0]["gold_mae_delta_a_minus_b"] == pytest.approx(0.1)
        assert pairs[0]["gold_mae_delta_interval"] == pytest.approx([0.1, 0.1])


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), True),
        (("data_kind",), "unknown"),
        (("unexpected",), "ignored?"),
        (("runs", "mock-a/v1", "protocol_sha256"), "0" * 64),
        (("runs", "mock-b/v1", "protocol_sha256"), "invalid"),
        (("runs", "mock-a/v1", "anchor_scores", "a1"), True),
        (("runs", "mock-b/v1", "anchor_scores", "a1"), "0.5"),
        (("runs", "mock-c/v1", "anchor_scores", "a1"), float("inf")),
        (("gold_scores", "a1"), -1),
        (("gold_scores", "a1"), float("nan")),
        (("gold_scores", "b2"), True),
        (("anchor_groups", "a1"), "reasoning"),
        (("anchor_groups", "a1"), "  "),
        (("anchor_groups", "extra"), "grounding"),
        (("runs", "mock-c/v1", "anchor_scores", "extra"), 0.5),
    ],
)
def test_reject_malformed_or_unmatched_study(study, path, value):
    obj = study
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises((ValueError, TypeError)):
        analyze_judge_study(study)


def test_no_silent_intersection_of_missing_ratings_or_models(study):
    del study["runs"]["mock-a/v1"]["anchor_scores"]["a1"]
    with pytest.raises(ValueError, match="exact gold anchor set"):
        analyze_judge_study(study)
    del study["runs"]["mock-a/v1"]
    with pytest.raises(ValueError, match="3 distinct"):
        analyze_judge_study(study)


def test_judge_study_cli_keeps_input_digest_and_refuses_overwrite(tmp_path, monkeypatch):
    output = tmp_path / "report.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop",
            "judge-study",
            "--input",
            str(EXAMPLE),
            "--output",
            str(output),
            "--bootstrap-resamples",
            "200",
            "--seed",
            "9",
        ],
    )
    assert main() == 0
    raw = output.read_bytes()
    report = json.loads(raw)
    assert report["input_sha256"] == hashlib.sha256(EXAMPLE.read_bytes()).hexdigest()
    assert report["overall"]["agreement"]["bootstrap"]["seed"] == 9
    assert main() == 3
    assert output.read_bytes() == raw


def test_judge_study_cli_rejects_duplicate_anchor_keys(tmp_path, monkeypatch, capsys):
    source, output = tmp_path / "duplicate.json", tmp_path / "report.json"
    source.write_bytes(EXAMPLE.read_bytes().replace(b'"a1": 0.2', b'"a1": 0.3, "a1": 0.2', 1))
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop",
            "judge-study",
            "--input",
            str(source),
            "--output",
            str(output),
        ],
    )
    assert main() == 3
    assert "duplicate JSON key" in capsys.readouterr().err
    assert not output.exists()
