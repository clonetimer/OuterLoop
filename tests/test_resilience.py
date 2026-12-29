"""Disk and process faults use disposable local workspaces only."""

import errno
import json
import threading
from pathlib import Path

import pytest

from outerloop import workbench_jobs
from outerloop.identity import tree_digest
from outerloop.workbench import Workspace

OPTS = {"name": "故障演练", "generations": 2, "limit": 25, "budget": 1536}


def _full():
    raise OSError(errno.ENOSPC, "simulated full disk")


def _join(ws):
    worker = ws.jobs.thread
    worker.join(timeout=25)
    assert not worker.is_alive()


def _fail_writes(monkeypatch, when):
    """Fail after writing part of a temporary file, before it can be published."""
    original = workbench_jobs.NamedTemporaryFile

    def temp(*args, **kwargs):
        stream = original(*args, **kwargs)
        write = stream.write

        def partial(raw):
            if when(json.loads(raw)):
                write(raw[:12])
                _full()
            return write(raw)

        stream.write = partial
        return stream

    monkeypatch.setattr(workbench_jobs, "NamedTemporaryFile", temp)


def test_partial_progress_write_before_start_leaves_no_file_or_lock(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    with monkeypatch.context() as patch:
        _fail_writes(patch, lambda data: True)
        with pytest.raises(OSError) as failure:
            ws.start(**OPTS)
        assert failure.value.errno == errno.ENOSPC
    assert [p.name for p in ws.jobs.folder.iterdir()] == [".worker.lock"]
    assert ws.jobs.list() == [] and ws.list() == []
    assert ws.create(**OPTS)["pending"] == "v2"


@pytest.mark.parametrize("bad_phase", ["baseline", "proposal", "candidate", "verified"])
def test_checkpoint_failure_stops_before_next_stage(tmp_path, monkeypatch, bad_phase):
    ws = Workspace(tmp_path)
    with monkeypatch.context() as patch:
        _fail_writes(
            patch,
            lambda data: data.get("phase") == bad_phase and data.get("status") == "running",
        )
        key = ws.start(**OPTS)["id"]
        _join(ws)
    job = Workspace(tmp_path).jobs.status(key)
    assert (job["status"], job["reason"], job["phase"]) == ("failed", "storage", bad_phase)
    assert ws.list() == []
    assert not (tmp_path / key / "experiment.json").exists()
    assert {p.name for p in ws.jobs.folder.iterdir()} == {".worker.lock", key + ".json"}


def test_result_marker_cannot_be_partially_published(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    good = ws.create(**OPTS)["id"]
    before = tree_digest(tmp_path / good)
    with monkeypatch.context() as patch:
        _fail_writes(patch, lambda data: data.get("type") == "outerloop-synthetic-v1")
        key = ws.start(**OPTS)["id"]
        _join(ws)
    assert ws.jobs.status(key)["reason"] == "storage"
    assert not (tmp_path / key / "experiment.json").exists()
    assert [run["id"] for run in Workspace(tmp_path).list()] == [good]
    assert tree_digest(tmp_path / good) == before
    assert ws.create(**OPTS)["id"] not in (good, key)


@pytest.mark.parametrize("successful", [False, True])
def test_lost_terminal_write_recovers_only_verified_result(tmp_path, monkeypatch, successful):
    ws = Workspace(tmp_path)
    uncaught = []
    original = ws.jobs._write

    def fault(job):
        if job["status"] != "running" or (not successful and job["phase"] == "proposal"):
            _full()
        original(job)

    with monkeypatch.context() as patch:
        patch.setattr(threading, "excepthook", uncaught.append)
        patch.setattr(ws.jobs, "_write", fault)
        key = ws.start(**OPTS)["id"]
        _join(ws)
    assert uncaught == []
    result = ws.jobs.status(key)
    assert result["progress_saved"] is False
    assert result["status"] == ("completed" if successful else "failed")
    original = tree_digest(tmp_path)
    reloaded = Workspace(tmp_path)
    recovered = reloaded.jobs.status(key)
    assert recovered["status"] == ("completed" if successful else "interrupted")
    assert tree_digest(tmp_path) == original
    assert reloaded.create(**OPTS)["id"] != key


def test_shutdown_cancels_and_joins_when_disk_remains_full(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    entered = threading.Event()
    stopping = threading.Event()

    def wait_for_stop(key, settings, progress):
        progress(1, "baseline")
        entered.set()
        assert stopping.wait(5)
        progress(1, "evidence")
        pytest.fail("continued after stop")

    key = ws.jobs.start(wait_for_stop, OPTS)["id"]
    assert entered.wait(5)

    def fault(job):
        stopping.set()
        _full()

    with monkeypatch.context() as patch:
        patch.setattr(ws.jobs, "_write", fault)
        ws.jobs.close()
    assert not ws.jobs.thread.is_alive()
    assert ws.jobs.status(key)["status"] == "cancelled"
    assert Workspace(tmp_path).jobs.status(key)["status"] == "interrupted"


def test_thread_start_oserror_releases_queue(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", lambda self: _full())
        with pytest.raises(ValueError):
            ws.start(**OPTS)
    ws.jobs.close()
    assert ws.jobs.list()[0]["reason"] == "worker"
    assert ws.create(**OPTS)["pending"] == "v2"


def test_marker_write_never_overwrites_existing_record(tmp_path, monkeypatch):
    from outerloop import workbench

    ws = Workspace(tmp_path)
    build = workbench.build_demo

    def compete(root, **kwargs):
        build(root, **kwargs)
        Path(root, "experiment.json").write_bytes(b"existing")

    monkeypatch.setattr(workbench, "build_demo", compete)
    key = ws.start(**OPTS)["id"]
    _join(ws)
    assert ws.jobs.status(key)["status"] == "failed"
    assert (tmp_path / key / "experiment.json").read_bytes() == b"existing"


@pytest.mark.parametrize("failure", ["fsync", "short", "replace"])
def test_old_checkpoint_survives_io_failure(monkeypatch, tmp_path, failure):
    path = tmp_path / "job.json"
    path.write_bytes(b"prior")
    if failure == "short":
        factory = workbench_jobs.NamedTemporaryFile

        def short(*args, **kwargs):
            stream = factory(*args, **kwargs)
            write = stream.write
            stream.write = lambda data: write(data[:1])
            return stream

        monkeypatch.setattr(workbench_jobs, "NamedTemporaryFile", short)
    else:
        monkeypatch.setattr(workbench_jobs.os, failure, lambda *args: _full())
    with pytest.raises(OSError):
        workbench_jobs.publish_record(path, b"replacement")
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == b"prior"
