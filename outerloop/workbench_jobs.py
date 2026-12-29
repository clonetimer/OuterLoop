"""Synthetic job progress. Never resume an incomplete campaign or repeat a model call."""

from __future__ import annotations

import errno
import os
import re
import secrets
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock, Thread

from .comparison import read_json

_ID = re.compile("[a-f0-9]{16}")
_BUSY = ("running", "stopping")
_PHASES = ("baseline", "evidence", "proposal", "candidate", "gate", "verified")


def _now():
    return datetime.now(timezone.utc).isoformat()


def options(name, generations, limit, budget):
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 48
        or not name.strip().isprintable()
    ):
        raise ValueError("实验名称应为 1 到 48 个可见字符")
    if type(limit) is not int or not 0 <= limit <= 100:
        raise ValueError("退化比例上限应为 0 到 100 的整数")
    if type(generations) is not int or not 2 <= generations <= 6:
        raise ValueError("请选择 2 至 6 代")
    if type(budget) is not int or not 256 <= budget <= 32768:
        raise ValueError("上下文限制应为 256 到 32768 字节")
    return {"name": name.strip(), "generations": generations, "limit": limit, "budget": budget}


class _Stopped(Exception):
    pass


def _locked(file) -> bool:
    """Acquire an OS lock released on close or process exit. Byte zero is reserved."""
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise


def publish_record(dest: Path, data: bytes, *, exclusive: bool = False):
    """Stage complete bytes locally. A failed write or flush must not publish a partial file."""
    path = None
    try:
        with NamedTemporaryFile(dir=dest.parent, delete=False) as temp:
            path = Path(temp.name)
            if temp.write(data) != len(data):
                raise OSError("short record write")
            temp.flush()
            os.fsync(temp.fileno())
        if not exclusive:
            os.replace(path, dest)
        elif os.name == "nt":
            os.rename(path, dest)  # Windows refuses to replace an existing destination.
        else:
            os.link(path, dest)  # Atomic, create-only publication on POSIX.
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


class RunQueue:
    """One background job per workspace. Other records are immutable on restart."""

    def __init__(self, root: Path, verified):
        self.verified = verified
        self.root = root
        self.folder = root / ".jobs"
        self.lock = RLock()
        self.current = None
        self.thread = None

    def _path(self, key):
        if not isinstance(key, str) or not _ID.fullmatch(key):
            raise ValueError("invalid job ID")
        if self.root.is_symlink() or self.folder.is_symlink():
            raise ValueError("unsafe job directory")
        path = self.folder / (key + ".json")
        if path.is_symlink():
            raise ValueError("unsafe job record")
        return path

    def _worker_file(self, create: bool):
        path = self.folder / ".worker.lock"
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("unsafe worker lock")
        flags = os.O_RDWR | (os.O_CREAT if create else 0) | getattr(os, "O_NOFOLLOW", 0)
        return os.fdopen(os.open(path, flags, 0o600), "r+b", buffering=0)

    def _other_worker(self, key):
        try:
            file = self._worker_file(create=False)
        except FileNotFoundError:
            return False
        with file:
            if _locked(file):
                return False
            file.seek(1)
            return file.read(16) == key.encode("ascii")

    def _write(self, job):
        publish_record(self._path(job["id"]), json_bytes(job))

    def _record_outcome(self, job):
        # Losing the final journal update cannot undo cancellation or a committed result.
        # On restart the last persisted checkpoint still requires a full replay.
        job.pop("progress_saved", None)
        try:
            self._write(job)
        except (OSError, ValueError):
            job["progress_saved"] = False

    def status(self, key: str) -> dict:
        with self.lock:
            path = self._path(key)
            if self.current and self.current["id"] == key:
                return deepcopy(self.current)
            if not path.is_file():
                raise ValueError("unknown job")
            saved = read_json(path.read_bytes())
            if (
                saved.get("id") != key
                or saved.get("status") not in (*_BUSY, "completed", "failed", "cancelled")
                or saved.get("phase") not in (*_PHASES, "queued")
                or not isinstance(saved.get("events"), list)
                or any(
                    not isinstance(event, dict)
                    or event.get("phase") not in _PHASES
                    or type(event.get("generation")) is not int
                    or not isinstance(event.get("at"), str)
                    for event in saved["events"]
                )
                or type(saved.get("generation")) is not int
                or not isinstance(saved.get("created"), str)
                or not isinstance(saved.get("options"), dict)
                or options(**saved["options"]) != saved["options"]
            ):
                raise ValueError("invalid progress record")
            if saved["status"] in _BUSY:
                if self._other_worker(key):
                    saved["other_worker"] = True
                else:
                    # A process can exit after publishing a result but before its final
                    # progress update. Only a complete verified replay can recover it.
                    saved["status"] = "completed" if self.verified(key) else "interrupted"
            return saved

    def list(self):
        with self.lock:
            if self.root.is_symlink() or self.folder.is_symlink():
                raise ValueError("unsafe job directory")
            items = []
            for path in self.folder.glob("*.json"):
                try:
                    items.append(self.status(path.stem))
                except (OSError, TypeError, KeyError, ValueError):
                    continue
            return sorted(items, key=lambda row: row["created"], reverse=True)

    def start(self, operation, settings):
        with self.lock:
            if self.current and self.current["status"] in _BUSY:
                raise ValueError("已有实验正在运行")
            key = secrets.token_hex(8)
            path = self._path(key)
            self.folder.mkdir(mode=0o700, exist_ok=True)
            if path.exists() or (self.root / key).exists():
                raise FileExistsError("job already exists")
            job = {
                "id": key,
                "options": settings,
                "generation": 0,
                "phase": "queued",
                "status": "running",
                "created": _now(),
                "events": [],
                "reason": None,
            }
            worker = self._worker_file(create=True)
            try:
                if not _locked(worker):
                    raise ValueError("已有实验正在运行")
                worker.seek(1)
                if worker.write(key.encode("ascii")) != len(key):
                    raise OSError("short worker lock write")
                self._write(job)
                self.current = job
                try:
                    self.thread = Thread(
                        target=self._run, args=(job, operation, worker), daemon=False
                    )
                    self.thread.start()
                except (OSError, RuntimeError) as exc:
                    self.thread = None
                    job.update(status="failed", reason="worker")
                    self._record_outcome(job)
                    raise ValueError("实验线程无法启动") from exc
            except BaseException:
                worker.close()
                raise
            return deepcopy(job)

    def run(self, operation, settings):
        """The original blocking API uses the same queue and admission lock."""
        with self.lock:
            key = self.start(operation, settings)["id"]
            thread = self.thread
        thread.join()
        if self.status(key)["status"] != "completed":
            raise ValueError("合成实验未完成，请检查运行记录")
        return key

    def _run(self, job, operation, worker):
        def progress(index, phase):
            with self.lock:
                if job["status"] == "stopping":
                    raise _Stopped
                job.update(generation=index, phase=phase)
                job["events"].append({"generation": index, "phase": phase, "at": _now()})
                self._write(job)

        status, reason = "failed", "verification"
        try:
            operation(job["id"], job["options"], progress)
        except _Stopped:
            status, reason = "cancelled", "user"
        except Exception as exc:  # noqa: BLE001 - isolate the background worker and never expose details.
            # Do not retain potentially sensitive tracebacks or file paths in the UI.
            status = "failed"
            reason = "storage" if isinstance(exc, OSError) else "verification"
            if isinstance(exc, ValueError) and "budget" in str(exc):
                reason = "budget"
        else:
            status, reason = "completed", None
        finally:
            with self.lock, worker:
                job.update(status=status, reason=reason)
                self._record_outcome(job)

    def stop(self, key):
        with self.lock:
            job = self.status(key)
            if job.get("other_worker"):
                raise ValueError("请在发起实验的服务中停止运行")
            if job["status"] == "running" and job["phase"] != "verified":
                self.current["status"] = "stopping"
                self._record_outcome(self.current)
            return self.status(key)

    def close(self):
        with self.lock:
            thread = self.thread
            if self.current and self.current["status"] == "running":
                self.stop(self.current["id"])
        if thread:
            thread.join()


def json_bytes(value):
    import json

    return (json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n").encode()
