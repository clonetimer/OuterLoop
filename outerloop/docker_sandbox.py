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
from dataclasses import dataclass
from pathlib import Path

from .evidence import load_evidence_snapshot


@dataclass(frozen=True)
class SandboxResult:
    image: str
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    evidence_tree_sha256: str
    duration_seconds: float


def _validate_image(image: str) -> None:
    if not (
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
        if "," in mount.split("src=", 1)[1].split(",", 1)[0]:
            raise ValueError("mount paths containing commas are not supported")
        args.extend(["--mount", mount])
    for key, value in sorted(env.items()):
        args.extend(["--env", f"{key}={value}"])
    args.append(image)
    args.extend(container_command)

    started = time.monotonic()
    timed_out = False
    stdout = stderr = ""
    exit_code = 1
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    finally:
        subprocess.run(
            [docker_executable, "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    return SandboxResult(
        image=image,
        exit_code=exit_code,
        timed_out=timed_out,
        stdout=stdout,
        stderr=stderr,
        evidence_tree_sha256=evidence_hash,
        duration_seconds=time.monotonic() - started,
    )
