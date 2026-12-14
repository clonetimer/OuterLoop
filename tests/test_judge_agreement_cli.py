import json

from outerloop.cli import main


def test_judge_agreement_cli_writes_reproducible_report(tmp_path, monkeypatch):
    source = tmp_path / "judges.json"
    output = tmp_path / "agreement.json"
    source.write_text(json.dumps({
        "anchor_scores": {
            "judge-a": {"a1": 0.1, "a2": 0.4, "a3": 0.7, "a4": 0.9},
            "judge-b": {"a1": 0.1, "a2": 0.4, "a3": 0.7, "a4": 0.9},
            "judge-c": {"a1": 0.1, "a2": 0.4, "a3": 0.7, "a4": 0.9},
        }
    }), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "judge-agreement", "--input", str(source),
         "--output", str(output), "--bootstrap-resamples", "300", "--seed", "9"],
    )
    assert main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["icc_2_1"] == 1.0
    assert report["n_anchors"] == 4
    assert report["bootstrap"]["seed"] == 9
    assert len(report["pairwise"]) == 3
