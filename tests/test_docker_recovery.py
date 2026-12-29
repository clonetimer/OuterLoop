"""Bounded fake CLI tests cover host lifecycle and diagnostics without a Docker daemon."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from outerloop import EvidenceSnapshot, run_docker_sandbox
from outerloop.docker_sandbox import _cleanup_container


@pytest.fixture
def fake_cli(tmp_path):
    # A real subprocess exercises host timeouts, pipe draining and cleanup invocation order.
    path = tmp_path / "docker"
    path.write_text(
        f"#!{sys.executable}\n" + r'''
import json
import sys
import time
from pathlib import Path
args = sys.argv[1:]
with Path(__file__).with_suffix(".log").open("a") as log:
    print(json.dumps(args), file=log)
if args[0] == "run":
    if args[-1] == "slow":
        print("started", flush=True)
        time.sleep(6)
    if args[-1] == "failed":
        sys.stderr.buffer.write(b"failed\xff")
        sys.exit(137)
    if args[-1] == "large":
        sys.stdout.buffer.write(b"x" * 150000)
        sys.stderr.buffer.write(b"y" * 150000)
if args[0] == "rm":
    # A normal --rm exit can already have removed the container.
    sys.exit(1)
if args[0] == "ps" and Path(__file__).with_suffix(".remaining").exists():
    print("orphan")
''',
        encoding="utf-8",
    )
    path.chmod(0o700)
    snapshot = EvidenceSnapshot(tmp_path, tmp_path / "evidence")
    snapshot.add_text("trace.txt", "approved")
    snapshot.freeze(source_run_id="R0", task_revision="task", gold_excluded=True)
    return path


def _run(path: Path, case: str, output="output", timeout=5):
    return run_docker_sandbox(
        docker_executable=str(path),
        image="sha256:" + "b" * 64,
        command=["python", case],
        evidence_dir=path.parent / "evidence",
        output_dir=path.parent / output,
        timeout_seconds=timeout,
    )


@pytest.mark.parametrize("case,code", [("slow", 124), ("failed", 137)])
def test_sandbox_failure_cleanup_then_fresh_run(fake_cli, case, code):
    result = _run(fake_cli, case, timeout=1 if case == "slow" else 5)
    assert not result.succeeded
    assert result.exit_code == code
    assert result.timed_out is (case == "slow")
    assert result.cleanup_verified is True
    if result.timed_out:
        assert "started" in result.stdout
    else:
        assert result.stderr == "failed\ufffd"
    calls = [json.loads(line) for line in fake_cli.with_suffix(".log").read_text().splitlines()]
    assert [c[0] for c in calls] == ["run", "rm", "ps"]
    assert calls[0][calls[0].index("--name") + 1] == result.container_name
    assert calls[1] == ["rm", "-f", result.container_name]
    assert "name=^/" + result.container_name + "$" in calls[2]
    with pytest.raises(ValueError, match="already exist"):
        _run(fake_cli, "success")
    fresh = _run(fake_cli, "success", output="fresh")
    assert fresh.succeeded
    assert fresh.container_name != result.container_name


def test_sandbox_reports_cleanup_uncertainty_even_after_success(fake_cli):
    fake_cli.with_suffix(".remaining").touch()
    result = _run(fake_cli, "success")
    assert result.exit_code == 0
    assert result.cleanup_verified is False
    assert not result.succeeded


def test_sandbox_drains_both_streams_with_bounded_capture(fake_cli):
    result = _run(fake_cli, "large")
    assert result.succeeded
    assert result.stdout == "x" * 65536
    assert result.stderr == "y" * 65536
    assert result.output_truncated is True


@pytest.mark.parametrize("problem", [OSError(), subprocess.TimeoutExpired("docker", 1), 1])
def test_missing_container_needs_successful_daemon_query(monkeypatch, problem):
    calls = []

    def invoke(args, **kwargs):
        calls.append(args[1])
        assert 0 < kwargs["timeout"] <= 30
        if args[1] == "rm":
            return subprocess.CompletedProcess(args, 1)
        if isinstance(problem, Exception):
            raise problem
        return subprocess.CompletedProcess(args, problem, stdout=b"")

    monkeypatch.setattr(subprocess, "run", invoke)
    assert not _cleanup_container("docker", "outerloop-1234")
    assert calls == ["rm", "ps"]


def test_mount_rejects_comma_before_creating_output(fake_cli):
    with pytest.raises(ValueError, match="comma"):
        _run(fake_cli, "success", output="broken,path")
    assert not fake_cli.with_suffix(".log").exists()
    assert not (fake_cli.parent / "broken,path").exists()
