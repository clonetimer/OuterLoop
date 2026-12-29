import json
import threading
import time

import pytest

from outerloop.identity import tree_digest
from outerloop.workbench import Workspace

OPTIONS = {"name": "流程复核", "generations": 2, "limit": 20, "budget": 1536}


def _wait(ws, key):
    end = time.monotonic() + 60
    while time.monotonic() < end:
        result = ws.jobs.status(key)
        if result["status"] not in ("running", "stopping"):
            return result
        time.sleep(0.05)
    raise AssertionError("job did not settle")


def test_live_generations_and_budget_failure_are_recoverable(tmp_path):
    ws = Workspace(tmp_path)
    failed = ws.start(**(OPTIONS | {"budget": 340}))
    job = _wait(ws, failed["id"])
    assert job["status"] == "failed" and job["reason"] == "budget"
    assert job["generation"] == 2 and job["phase"] == "proposal"
    source = tmp_path / job["id"]
    assert not (source / "series/generation-002/R1").exists()
    assert ws.list() == []
    digest = tree_digest(source)
    reloaded = Workspace(tmp_path)
    assert reloaded.jobs.list() == [job]
    fresh = reloaded.start(**(job["options"] | {"budget": 1536}))
    assert fresh["id"] != job["id"]
    done = _wait(reloaded, fresh["id"])
    assert done["status"] == "completed" and done["phase"] == "verified"
    assert done["generation"] == 2 and reloaded.view(done["id"])["pending"] == "v2"
    assert tree_digest(source) == digest
    assert len(reloaded.list()) == 1
    assert all({"generation", "phase", "at"} == set(row) for row in done["events"])
    assert [x["phase"] for x in done["events"] if x["generation"] == 2] == [
        "baseline",
        "evidence",
        "proposal",
        "candidate",
        "gate",
        "verified",
    ]


def test_cancellation_stops_before_next_evaluation(monkeypatch, tmp_path):
    ws = Workspace(tmp_path)
    entered, release = threading.Event(), threading.Event()
    from outerloop import offline_history

    original = offline_history._scores

    def slow(generation, instructions):
        if generation == 0:
            entered.set()
            assert release.wait(timeout=20)
        return original(generation, instructions)

    monkeypatch.setattr(offline_history, "_scores", slow)
    key = ws.start(**OPTIONS)["id"]
    try:
        assert entered.wait(10)
        assert ws.jobs.status(key)["phase"] == "baseline"
        assert not ws.list()
        with pytest.raises(ValueError):
            ws.start(**OPTIONS)
        assert ws.jobs.stop(key)["status"] == "stopping"
    finally:
        release.set()
    job = _wait(ws, key)
    assert job["status"] == "cancelled"
    assert not (tmp_path / key / "series/generation-001/R1").exists()
    assert not (tmp_path / key / "experiment.json").exists()
    assert ws.jobs.stop(key)["status"] == "cancelled"


def test_restart_does_not_resume_or_change_unfinished_run(tmp_path):
    ws = Workspace(tmp_path)
    job = _wait(ws, ws.start(**(OPTIONS | {"budget": 256}))["id"])
    path = tmp_path / ".jobs" / (job["id"] + ".json")
    path.write_text(json.dumps(job | {"status": "running", "reason": None}), encoding="utf-8")
    digest = tree_digest(tmp_path)
    restarted = Workspace(tmp_path)
    assert restarted.jobs.status(job["id"])["status"] == "interrupted"
    assert tree_digest(tmp_path) == digest


@pytest.mark.parametrize("bad", [0, True, 1024.5, 32769, "1536"])
def test_invalid_limits_rejected_before_storage(tmp_path, bad):
    ws = Workspace(tmp_path)
    with pytest.raises(ValueError):
        ws.start(**(OPTIONS | {"budget": bad}))
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError):
        ws.jobs.status("../secret")


def test_job_storage_symlink_is_rejected(tmp_path):
    ws = Workspace(tmp_path / "workspace")
    destination = tmp_path / "other"
    destination.mkdir()
    (ws.root / ".jobs").symlink_to(destination, target_is_directory=True)
    with pytest.raises(ValueError):
        ws.start(**OPTIONS)
    assert not list(destination.iterdir())


def test_failed_thread_never_wedges_workspace(tmp_path, monkeypatch):
    workspace = Workspace(tmp_path)

    def blocked(thread):
        raise RuntimeError("thread unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", blocked)
        with pytest.raises(ValueError):
            workspace.start(**OPTIONS)
    workspace.jobs.close()
    assert workspace.jobs.list()[0]["status"] == "failed"
    assert _wait(workspace, workspace.start(**OPTIONS)["id"])["status"] == "completed"


def test_active_job_is_visible_but_only_owner_can_stop(tmp_path):
    owner, viewer = Workspace(tmp_path), Workspace(tmp_path)
    entered, finish = threading.Event(), threading.Event()

    def hold(key, options, progress):
        progress(1, "baseline")
        entered.set()
        assert finish.wait(10)
        progress(1, "evidence")

    key = owner.jobs.start(hold, OPTIONS)["id"]
    try:
        assert entered.wait(5)
        assert viewer.jobs.status(key)["status"] == "running"
        with pytest.raises(ValueError):
            viewer.jobs.stop(key)
        with pytest.raises(ValueError):
            viewer.start(**OPTIONS)
        with pytest.raises(ValueError):
            viewer.create(**OPTIONS)
        assert owner.jobs.stop(key)["status"] == "stopping"
    finally:
        finish.set()
        owner.jobs.close()
    assert viewer.jobs.status(key)["status"] == "cancelled"


def test_stale_job_requires_verified_result(tmp_path):
    workspace = Workspace(tmp_path)
    key = workspace.start(**OPTIONS)["id"]
    job = _wait(workspace, key)
    path = tmp_path / ".jobs" / (key + ".json")
    path.write_text(json.dumps(job | {"status": "running"}), encoding="utf-8")
    assert Workspace(tmp_path).jobs.status(key)["status"] == "completed"
    (tmp_path / key / "experiment.json").write_text("", encoding="utf-8")
    assert Workspace(tmp_path).jobs.status(key)["status"] == "interrupted"


def test_bad_timestamp_does_not_hide_other_experiments(tmp_path):
    ws = Workspace(tmp_path)
    good, broken = [ws.create(**OPTIONS)["id"] for _ in range(2)]
    marker = tmp_path / broken / "experiment.json"
    data = json.loads(marker.read_bytes())
    marker.write_text(json.dumps(data | {"created": None}), encoding="utf-8")
    valid, invalid = ws.list()
    assert valid["id"] == good and invalid["id"] == broken and invalid["invalid"]


def test_attachment_rejection_cannot_create_directory_in_source(tmp_path):
    root = tmp_path / "inside"
    with pytest.raises(ValueError):
        Workspace(root, [tmp_path])
    assert not root.exists()
