"""Docker sandbox runner for untrusted evolution processes.

The runner requires an immutable image digest and enforces no network, no
GPU device passthrough, a read-only root filesystem, read-only evidence,
resource limits, dropped Linux capabilities, and a non-root UID.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .evidence import load_evidence_snapshot


def _completed_successfully(
    exit_code: int,
    timed_out: bool,
    container_name: str | None,
    cleanup_verified: bool | None,
) -> bool:
    """Use the same completion rule for both host results and retained receipts."""
    if type(exit_code) is not int or exit_code != 0 or timed_out is not False:
        return False
    if container_name is None:
        # Offline callbacks with no Docker container cannot attest a daemon check.
        return cleanup_verified is None
    return isinstance(container_name, str) and bool(container_name.strip()) and cleanup_verified is True


@dataclass(frozen=True)
class SandboxResult:
    image: str
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    evidence_tree_sha256: str
    duration_seconds: float
    container_name: str | None = None
    cleanup_verified: bool | None = None
    output_truncated: bool = False

    @property
    def succeeded(self) -> bool:
        return _completed_successfully(
            self.exit_code, self.timed_out, self.container_name, self.cleanup_verified
        )

    def diagnostics(self) -> dict:
        """Operational state only. Keep untrusted stream contents out of campaign records."""
        return {
            "image": self.image,
            "container_name": self.container_name,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "duration_seconds": self.duration_seconds,
            "cleanup_verified": self.cleanup_verified,
            "output_truncated": self.output_truncated,
        }


def _drain(stream: BinaryIO, limit: int = 65536) -> tuple[str, bool]:
    """Drain to EOF even after the retained diagnostic prefix reaches its limit."""
    prefix = bytearray()
    truncated = False
    while chunk := stream.read(16384):
        room = limit - len(prefix)
        truncated |= len(chunk) > room
        prefix.extend(chunk[:room])
    return prefix.decode("utf-8", errors="replace"), truncated


def _run_container(args: list[str], timeout: int) -> tuple[int, bool, str, str, bool]:
    # Reading both pipes concurrently prevents a full stderr pipe stalling stdout.
    with (
        subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process,
        ThreadPoolExecutor(max_workers=2) as readers,
    ):
        timed_out = False
        try:
            out = readers.submit(_drain, process.stdout)
            err = readers.submit(_drain, process.stderr)
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            code = 124
        finally:
            # Reap the CLI before joining pipe readers on timeout or interruption.
            if process.poll() is None:
                process.kill()
                process.wait()
        stdout, out_truncated = out.result()
        stderr, err_truncated = err.result()
    return code, timed_out, stdout, stderr, out_truncated or err_truncated


def _cleanup_container(docker: str, name: str) -> bool:
    """Auto-removal can race rm. Require a successful, empty exact-name lookup."""
    try:
        subprocess.run(
            [docker, "rm", "-f", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        # The daemon may still have completed the removal.
        pass
    try:
        check = subprocess.run(
            [docker, "ps", "--all", "--quiet", "--filter", f"name=^/{name}$"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return check.returncode == 0 and not check.stdout.strip()


def _validate_image(image: str) -> None:
    if not isinstance(image, str) or not (
        re.fullmatch(r"[A-Za-z0-9./_:-]+@sha256:[0-9a-f]{64}", image)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", image)
    ):
        raise ValueError("sandbox image must be pinned by an immutable sha256 digest")


def _validate_limits(
    *,
    timeout_seconds: int,
    cpus: float,
    memory: str,
    pids_limit: int,
) -> None:
    """Reject malformed or unbounded resource budgets before invoking Docker."""
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int)
        or not 1 <= timeout_seconds <= 86_400
    ):
        raise ValueError("timeout_seconds must be an integer between 1 and 86400")
    if (
        isinstance(cpus, bool)
        or not isinstance(cpus, int | float)
        or not math.isfinite(float(cpus))
        or not 0 < float(cpus) <= 64
    ):
        raise ValueError("cpus must be finite and in (0, 64]")
    match = (
        re.fullmatch(r"([1-9][0-9]*)(k|m|g)", memory)
        if isinstance(memory, str)
        else None
    )
    if not match:
        raise ValueError("memory must be a Docker size such as 128m or 16g")
    amount = int(match.group(1))
    multiplier = {"k": 1024, "m": 1024**2, "g": 1024**3}[match.group(2)]
    memory_bytes = amount * multiplier
    if not 64 * 1024**2 <= memory_bytes <= 256 * 1024**3:
        raise ValueError("memory must be between 64m and 256g")
    if (
        isinstance(pids_limit, bool)
        or not isinstance(pids_limit, int)
        or not 1 <= pids_limit <= 4096
    ):
        raise ValueError("pids_limit must be an integer between 1 and 4096")


def _validate_env(environment: dict[str, str]) -> None:
    forbidden = {"API_KEY", "TOKEN", "SECRET", "PASSWORD", "AUTHORIZATION", "HEADERS"}
    for key, value in environment.items():
        upper = key.upper()
        if key != upper or not re.fullmatch(r"[A-Z][A-Z0-9_]*", upper):
            raise ValueError(f"invalid environment variable name: {key}")
        if any(part in upper for part in forbidden):
            raise ValueError("credentials must not be passed into the evolution container")
        if not (upper.startswith("OUTERLOOP_") or upper == "REMOTE_PROXY"):
            raise ValueError(f"environment variable is not allow-listed: {key}")
        if not isinstance(value, str) or "\n" in value or "\r" in value:
            raise ValueError(f"invalid environment value: {key}")


def run_docker_sandbox(
    *,
    image: str,
    command: list[str],
    evidence_dir: str | Path,
    output_dir: str | Path,
    model_socket_dir: str | Path | None = None,
    environment: dict[str, str] | None = None,
    timeout_seconds: int = 600,
    cpus: float = 4.0,
    memory: str = "16g",
    pids_limit: int = 128,
    docker_executable: str = "docker",
) -> SandboxResult:
    """Run one untrusted process in a constrained Docker container; no retries."""
    _validate_image(image)
    if not command or any(not isinstance(arg, str) or not arg for arg in command):
        raise ValueError("command must be a non-empty argv list")
    _validate_limits(
        timeout_seconds=timeout_seconds,
        cpus=cpus,
        memory=memory,
        pids_limit=pids_limit,
    )
    if shutil.which(docker_executable) is None:
        raise RuntimeError("Docker CLI is not installed")

    evidence = Path(evidence_dir)
    _manifest, _files, evidence_hash = load_evidence_snapshot(
        evidence,
        require_gold_excluded=True,
    )
    if evidence.stat().st_mode & 0o222:
        raise ValueError("evidence directory must be read-only before container launch")

    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise ValueError("sandbox output directory must not already exist")
    if evidence.resolve() == output.resolve() or evidence.resolve().is_relative_to(output.resolve()):
        raise ValueError("evidence and output directories must be separate")
    if output.resolve().is_relative_to(evidence.resolve()):
        raise ValueError("output directory cannot be inside evidence")
    sources = [evidence, output]
    if model_socket_dir is not None:
        sources.append(Path(model_socket_dir))
    if any("," in str(source.resolve()) for source in sources):
        raise ValueError("mount paths containing commas are not supported")
    output.mkdir(parents=True)
    output.chmod(0o770)
    container_gid = output.stat().st_gid
    host_uid = os.getuid() if hasattr(os, "getuid") else 65534
    container_uid = host_uid if host_uid != 0 else 65534

    mounts = [
        f"type=bind,src={evidence.resolve()},dst=/evidence,readonly",
        f"type=bind,src={output.resolve()},dst=/output",
    ]
    if model_socket_dir is not None:
        socket_dir = Path(model_socket_dir)
        socket_path = socket_dir / "endpoint.sock"
        if (
            socket_dir.is_symlink()
            or not socket_dir.is_dir()
            or socket_path.is_symlink()
            or not socket_path.is_socket()
        ):
            raise ValueError("model relay mount must contain a Unix endpoint.sock")
        if {item.name for item in socket_dir.iterdir()} != {"endpoint.sock"}:
            raise ValueError("model relay mount directory may contain only endpoint.sock")
        if socket_dir.stat().st_gid != container_gid:
            raise ValueError("model relay and output directories must share a group")
        mounts.append(f"type=bind,src={socket_dir.resolve()},dst=/run/model-api,readonly")

    env = dict(environment or {})
    container_command = list(command)
    if model_socket_dir is not None:
        if env.get("REMOTE_PROXY") not in (
            None,
            "http://127.0.0.1:8765",
            "http://127.0.0.1:8765/v1",
        ):
            raise ValueError("REMOTE_PROXY must target the isolated loopback relay")
        env.setdefault("REMOTE_PROXY", "http://127.0.0.1:8765")
        container_command = [
            "python", "-m", "outerloop.relay_bridge",
            "--socket", "/run/model-api/endpoint.sock",
            "--listen-host", "127.0.0.1",
            "--port", "8765",
            "--",
            *command,
        ]
    _validate_env(env)
    env["NVIDIA_VISIBLE_DEVICES"] = "void"
    env["CUDA_VISIBLE_DEVICES"] = ""

    container_name = f"outerloop-{uuid.uuid4().hex[:16]}"
    args = [
        docker_executable, "run", "--name", container_name, "--rm",
        "--network=none",
        "--log-driver=none",
        f"--cpus={cpus}",
        f"--memory={memory}",
        f"--pids-limit={pids_limit}",
        "--read-only",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        f"--user={container_uid}:{container_gid}",
        "--ipc=private",
        "--shm-size=64m",
        "--ulimit=core=0:0",
        "--ulimit=nofile=1024:1024",
        "--workdir=/workspace",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m",
        "--tmpfs=/workspace:rw,noexec,nosuid,nodev,size=256m",
    ]
    for mount in mounts:
        args.extend(["--mount", mount])
    for key, value in sorted(env.items()):
        args.extend(["--env", f"{key}={value}"])
    args.append(image)
    args.extend(container_command)

    started = time.monotonic()
    try:
        exit_code, timed_out, stdout, stderr, truncated = _run_container(args, timeout_seconds)
    finally:
        cleanup_verified = _cleanup_container(docker_executable, container_name)

    return SandboxResult(
        image=image,
        exit_code=exit_code,
        timed_out=timed_out,
        stdout=stdout,
        stderr=stderr,
        evidence_tree_sha256=evidence_hash,
        duration_seconds=time.monotonic() - started,
        container_name=container_name,
        cleanup_verified=cleanup_verified,
        output_truncated=truncated,
    )
