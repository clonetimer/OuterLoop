"""Exercise a trusted portable workbench under controlled local interruption and storage faults."""

from __future__ import annotations

import argparse
import errno
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

_SETTINGS = {"name": "工作台恢复演练", "generations": 2, "limit": 25, "budget": 1536}

# The child pauses at a real checkpoint, after the journal write. The supervisor
# kills only this disposable process. A finite wait avoids stranded workers if
# the supervisor itself exits unexpectedly.
_HELD_WORKER = """
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from outerloop.workbench import Workspace

ws = Workspace(Path(sys.argv[2]))
def hold(key, settings, progress):
    def stage(index, phase):
        progress(index, phase)
        if index == 2 and phase == "candidate":
            Path(sys.argv[3]).write_text(key, encoding="ascii")
            time.sleep(120)
            raise TimeoutError("expected the supervisor to terminate the worker")
    ws._create(key, settings, stage)

ws.jobs.run(hold, {"name": "interrupted", "generations": 2, "limit": 25, "budget": 1536})
"""


def _check(condition, message):
    if not condition:
        raise RuntimeError(message)


def _interrupt(app, workspace, signal):
    command = [
        sys.executable,
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        _HELD_WORKER,
        str(app),
        str(workspace.root),
        str(signal),
    ]
    with subprocess.Popen(command, cwd=signal.parent) as child:
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                _check(child.poll() is None, "child exited before the checkpoint")
                if signal.is_file() and signal.stat().st_size == 16:
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError("child checkpoint not reached")
            key = signal.read_text(encoding="ascii")
            state = workspace.jobs.status(key)
            _check(
                state.get("other_worker")
                and (state["generation"], state["phase"], state["status"])
                == (2, "candidate", "running"),
                "could not identify live owner",
            )

            def contend(_):
                try:
                    workspace.start(**_SETTINGS)
                except ValueError:
                    return True
                return False

            with ThreadPoolExecutor(max_workers=4) as clients:
                _check(all(clients.map(contend, range(12))), "concurrent writer was admitted")
            _check(child.poll() is None, "child exited during contention")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=30)
        _check(child.returncode != 0, "the interrupted process exited normally")
    return key


def _storage_failure(workspace):
    from outerloop import workbench_jobs

    # Fail a progress write after a few bytes, without consuming extra disk.
    # Leave the storage fault in place through the final journal update.
    factory = workbench_jobs.NamedTemporaryFile
    faults = []

    def partial_file(*args, **kwargs):
        stream = factory(*args, **kwargs)
        write = stream.write

        def partial(data):
            record = json.loads(data)
            if record.get("generation") == 2 and record.get("phase") == "proposal":
                faults.append(record["status"])
                write(data[:12])
                raise OSError(errno.ENOSPC, "simulated full disk")
            return write(data)

        stream.write = partial
        return stream

    with patch.object(workbench_jobs, "NamedTemporaryFile", partial_file):
        key = workspace.start(**_SETTINGS)["id"]
        thread = workspace.jobs.thread
        thread.join(timeout=90)
        _check(not thread.is_alive(), "worker did not stop on write failure")
    _check(faults == ["running", "failed"], "expected checkpoint and outcome writes to fail")
    job = workspace.jobs.status(key)
    _check(
        job["status"] == "failed"
        and job["reason"] == "storage"
        and job.get("progress_saved") is False,
        "lost the failed job or claimed a durable outcome",
    )
    allowed = {".worker.lock", *(j["id"] + ".json" for j in workspace.jobs.list())}
    _check(
        {path.name for path in workspace.jobs.folder.iterdir()} == allowed,
        "unexpected temporary progress file",
    )
    return key


def _exercise(app, home, cycles):
    from outerloop.identity import tree_digest
    from outerloop.workbench import Workspace

    root = home / "离线 工作区"
    ws = Workspace(root)

    def snapshot(key):
        record = root / ".jobs" / f"{key}.json"
        return tree_digest(root / key), record.read_bytes()

    initial = ws.create(**_SETTINGS)
    _check((initial["active"], initial["pending"]) == ("v1", "v2"), "unexpected initial state")
    first = initial["id"]
    frozen = {first: snapshot(first)}
    killed = _interrupt(app, ws, home / "checkpoint")
    frozen[killed] = snapshot(killed)
    restarted = Workspace(root)
    _check(restarted.jobs.status(killed)["status"] == "interrupted", "crash not detected")
    full = _storage_failure(restarted)
    frozen[full] = snapshot(full)
    _check(
        not (root / full / "series/generation-002/R1").exists(),
        "candidate evaluation started after the storage fault",
    )
    ws = Workspace(root)
    _check([item["id"] for item in ws.list()] == [first], "published an incomplete experiment")
    for key in (killed, full):
        _check(not (root / key / "experiment.json").exists(), "unexpected completion marker")
        _check(ws.jobs.status(key)["status"] == "interrupted", "lost interrupted job")

    seen = set()
    for _ in range(cycles):
        run = ws.create(**_SETTINGS)
        key = run["id"]
        _check(key not in frozen and key not in seen, "a directory was reused")
        _check((run["active"], run["pending"]) == ("v1", "v2"), "unexpected activation")
        _check(ws.jobs.status(key)["status"] == "completed", "incomplete repeated job")
        seen.add(key)
    replay = Workspace(root)
    rows = replay.list()
    _check(
        {row["id"] for row in rows if not row.get("invalid")} == seen | {first}
        and len(rows) == cycles + 1,
        "replay failed",
    )
    for key, before in frozen.items():
        _check(snapshot(key) == before, "previous experiment or progress record changed")
    _check(len(replay.jobs.list()) == cycles + 3, "unexpected extra or missing job")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--cycles", type=int, default=3, help="fresh two-generation runs, 1 to 100")
    args = parser.parse_args()
    app = args.app.resolve(strict=True)
    if not 1 <= args.cycles <= 100:
        parser.error("cycles must be from 1 to 100")
    _check(sys.flags.isolated and sys.flags.no_site and app.is_file(), "use python -I -S")
    sys.path.insert(0, str(app))
    import outerloop

    _check(Path(outerloop.__file__).is_relative_to(app), "unexpected import source")
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="ol recovery ") as tempdir:
        try:
            _exercise(app, Path(tempdir), args.cycles)
        finally:
            # The synthetic fixtures freeze files as read-only, including on Windows.
            for base, _, files in os.walk(tempdir):
                for name in files:
                    path = Path(base) / name
                    if not path.is_symlink():
                        path.chmod(path.stat().st_mode | stat.S_IWUSR)
    print(
        f"Portable recovery PASS ({sys.platform}, {time.monotonic() - start:.1f}s): "
        f"12 blocked writers, forced exit, simulated ENOSPC, {args.cycles} fresh runs, "
        "unchanged results and checkpoints"
    )


if __name__ == "__main__":
    main()
