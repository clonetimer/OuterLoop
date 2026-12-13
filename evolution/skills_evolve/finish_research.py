"""Stop background writers in an exclusive container before collection.

Called by the verifier.collect hook. It refuses to run outside a container:
killing host processes would be destructive and unrelated to evolution.
Windows has no /proc, so this script is Linux-container-only by design;
the local test suite checks its guard behavior without executing kills.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import time


def in_container() -> bool:
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def ancestor_pids(pid: int, proc: Path = Path("/proc")) -> set[int]:
    excluded = {1, pid}
    while pid > 1:
        try:
            pid = int((proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (FileNotFoundError, ValueError):
            break
        if pid in excluded:
            break
        excluded.add(pid)
    return excluded


def running(pid: int) -> bool:
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0]
        return stat != "Z"
    except FileNotFoundError:
        return False


def stop_writers(output_dir: Path = Path("/app/output"), *, sleep=time.sleep, monotonic=time.monotonic) -> dict:
    """Terminate all processes except self and PID 1; write a receipt outside the package."""
    if not in_container():
        raise RuntimeError("Research collection cleanup requires an exclusive task container")

    excluded = ancestor_pids(os.getpid())
    targets = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) in excluded:
            continue
        try:
            pid = int(entry.name)
            name = (entry / "comm").read_text().strip()
            os.kill(pid, signal.SIGTERM)
            targets.append({"pid": pid, "name": name})
        except (FileNotFoundError, ProcessLookupError):
            pass

    sleep(2)
    for item in targets:
        try:
            os.kill(item["pid"], signal.SIGKILL)
        except ProcessLookupError:
            pass

    deadline = monotonic() + 5
    while any(running(item["pid"]) for item in targets):
        if monotonic() >= deadline:
            raise RuntimeError("Background processes did not stop; experience cannot be frozen")
        sleep(0.05)

    output_dir.mkdir(parents=True, exist_ok=True)
    receipt = output_dir / "skills-evolve-collection.json"
    receipt.write_text(json.dumps({"stopped_processes": targets}, indent=2) + "\n", encoding="utf-8")
    return {"receipt": str(receipt), "stopped_processes": targets}


def main() -> None:
    stop_writers()


if __name__ == "__main__":
    main()
