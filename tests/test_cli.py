import json

from outerloop.cli import main


def test_cli_compare_writes_auditable_gate_report(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r0 = tmp_path / "r0.json"
    output = tmp_path / "report.json"
    r1.write_text(
        json.dumps([{"item_id": str(i), "score": 1.0} for i in range(30)]),
        encoding="utf-8",
    )
    r0.write_text(
        json.dumps([{"item_id": str(i), "score": 0.9} for i in range(30)]),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop", "compare",
            "--r1", str(r1),
            "--r0", str(r0),
            "--output", str(output),
            "--safety-passed",
            "--approval-record", "human-review-001",
        ],
    )
    assert main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["paired_report"]["n_pairs"] == 30
    assert report["gate"]["passed"] is True
    assert report["approval_record"] == "human-review-001"


def test_cli_compare_fails_closed_without_safety_and_approval(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r0 = tmp_path / "r0.json"
    output = tmp_path / "report.json"
    r1.write_text(json.dumps([{"item_id": str(i), "score": 1.0} for i in range(30)]))
    r0.write_text(json.dumps([{"item_id": str(i), "score": 0.9} for i in range(30)]))
    monkeypatch.setattr(
        "sys.argv",
        ["outerloop", "compare", "--r1", str(r1), "--r0", str(r0), "--output", str(output)],
    )
    assert main() == 3
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["gate"]["passed"] is False
    assert "safety_not_passed" in report["gate"]["reasons"]
    assert "human_approval_missing" in report["gate"]["reasons"]
