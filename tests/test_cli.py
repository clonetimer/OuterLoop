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
            "--campaign-id", "campaign-cli-001",
        ],
    )
    assert main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["paired_report"]["n_pairs"] == 30
    assert report["campaign_id"] == "campaign-cli-001"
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


def test_cli_compare_writes_slice_reports_and_enforces_slice_gates(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r0 = tmp_path / "r0.json"
    output = tmp_path / "report.json"
    r1_rows = [
        {"item_id": "easy-1", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "easy-2", "score": 1.0, "metadata": {"slice": "easy"}},
        {"item_id": "hard-1", "score": 0.0, "metadata": {"slice": "hard"}},
    ]
    r0_rows = [
        {"item_id": "easy-1", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "easy-2", "score": 0.0, "metadata": {"slice": "easy"}},
        {"item_id": "hard-1", "score": 0.5, "metadata": {"slice": "hard"}},
    ]
    r1.write_text(json.dumps(r1_rows), encoding="utf-8")
    r0.write_text(json.dumps(r0_rows), encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop", "compare", "--r1", str(r1), "--r0", str(r0),
            "--output", str(output), "--slice-field", "slice",
            "--min-slice-mean-delta", "0",
            "--safety-passed", "--approval-record", "review-1",
        ],
    )
    assert main() == 3
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["slice_reports"]["hard"]["mean_delta"] == -0.5
    assert any(reason.startswith("slice_mean_delta_below_threshold:hard") for reason in payload["gate"]["reasons"])


def test_cli_replicate_aggregates_multiple_campaign_reports(tmp_path, monkeypatch):
    paths = []
    for index, delta in enumerate((0.1, 0.12, 0.11, 0.09, 0.13)):
        path = tmp_path / f"campaign-{index}.json"
        path.write_text(
            json.dumps({"campaign_id": f"run-{index}", "paired_report": {"n_pairs": 30, "mean_delta": delta}}),
            encoding="utf-8",
        )
        paths.append(path)
    output = tmp_path / "replication.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "outerloop", "replicate", "--reports", *map(str, paths),
            "--output", str(output), "--safety-passed",
            "--approval-record", "replication-review-1",
        ],
    )
    assert main() == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["replication_report"]["n_campaigns"] == 5
    assert payload["gate"]["passed"] is True
