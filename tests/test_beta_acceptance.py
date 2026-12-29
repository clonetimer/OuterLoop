"""Fast failure-path tests. CI exercises the success path on an actual built wheel."""

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify_beta_wheel.py"


def _run(workspace, wheel, output):
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--wheel", str(wheel), "--output", str(output)],
        cwd=workspace,
        check=False,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(workspace), "API_KEY": "private-test-value"},
        timeout=60,
    )
    assert result.returncode == 3 and not result.stderr
    assert str(workspace).encode() not in result.stdout
    assert b"private-test-value" not in result.stdout
    summary = json.loads(result.stdout)
    assert summary["result"] == "failed"
    return summary


@pytest.mark.parametrize("count", [0, 2])
def test_no_implicit_selection_of_missing_or_ambiguous_wheels(tmp_path, count):
    for index in range(count):
        (tmp_path / f"outerloop-0.{index}-py3-none-any.whl").write_bytes(b"")
    out = tmp_path / "failed report.json"
    result = _run(tmp_path, tmp_path, out)
    assert result["failed_step"] == "wheel"
    assert result == json.loads(out.read_bytes())


@pytest.mark.parametrize("partial", [False, True])
def test_missing_or_truncated_workbench_fails_before_install(tmp_path, partial):
    path = tmp_path / "outerloop-0.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as wheel:
        for item in (
            "__init__.py",
            "series_report.html",
            "evaluation_report.html",
            "evaluation_report.py",
            "workbench_flow.py",
            "lesson_policy_v2.json",
            "offline_history.py",
            "cli.py",
            "workbench.py",
            "workbench_http.py",
            "lesson_policy.json",
        ):
            wheel.writestr("outerloop/" + item, "placeholder")
        if partial:
            wheel.writestr("outerloop/workbench.html", '<html><script>"use strict";')
    out = tmp_path / "failed.json"
    result = _run(tmp_path, path, out)
    assert result["failed_step"] == "package_resources"
    assert result == json.loads(out.read_bytes())


def test_previous_acceptance_record_is_immutable(tmp_path):
    record = tmp_path / "previous.json"
    record.write_bytes(b"prior evidence")
    result = _run(tmp_path, tmp_path / "missing.whl", record)
    assert result["failed_step"] == "output"
    assert record.read_bytes() == b"prior evidence"
