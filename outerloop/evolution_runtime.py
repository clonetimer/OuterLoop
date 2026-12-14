"""Wire the one-shot campaign to the real Docker sandbox and host model relay."""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable
from pathlib import Path

from .docker_sandbox import SandboxResult, run_docker_sandbox
from .model_relay import gateway_target
from .model_relay_server import RelayConfig, UnixModelRelay


def make_docker_researcher(
    *,
    image: str,
    command: list[str],
    relay_config: RelayConfig,
    timeout_seconds: int = 600,
    cpus: float = 4.0,
    memory: str = "16g",
    pids_limit: int = 128,
) -> Callable[[Path, Path], SandboxResult]:
    """Create a campaign researcher callback backed by Docker and a host-only relay.

    The container sees /evidence and /output/experience, but never the host
    provider credential. The host owns the Unix relay and the output copy step.
    """
    if not image or not command:
        raise ValueError("an immutable image and non-empty command are required")

    def research(evidence_dir: Path, experience_dir: Path) -> SandboxResult:
        collection_dir = experience_dir.parent
        output_dir = collection_dir / "sandbox-output"
        relay_dir = collection_dir / "model-relay"
        if output_dir.exists() or relay_dir.exists() or experience_dir.exists():
            raise ValueError("campaign output, relay, and experience paths must be new")

        relay_dir.mkdir(parents=True)
        relay = UnixModelRelay(relay_dir / "endpoint.sock", relay_config)
        relay_ready = threading.Event()

        def serve_relay() -> None:
            relay_ready.set()
            relay.serve_forever()

        relay_thread = threading.Thread(target=serve_relay, daemon=True)
        relay_thread.start()
        if not relay_ready.wait(timeout=5):
            relay.close()
            relay_dir.rmdir()
            raise RuntimeError("host model relay failed to start")
        try:
            result = run_docker_sandbox(
                image=image,
                command=command,
                evidence_dir=evidence_dir,
                output_dir=output_dir,
                model_socket_dir=relay_dir,
                environment={
                    "REMOTE_PROXY": gateway_target(
                        "http://127.0.0.1:8765",
                        codex=relay_config.codex,
                    )
                },
                timeout_seconds=timeout_seconds,
                cpus=cpus,
                memory=memory,
                pids_limit=pids_limit,
            )
        finally:
            relay.shutdown()
            relay_thread.join(timeout=5)
            relay.close()
            relay_dir.rmdir()

        if result.timed_out or result.exit_code != 0:
            return result
        if output_dir.is_symlink() or not output_dir.is_dir():
            raise ValueError("Docker sandbox output directory is missing or unsafe")
        entries = list(output_dir.iterdir())
        if len(entries) != 1 or entries[0].name != "experience" or entries[0].is_symlink():
            raise ValueError("sandbox output must contain only the experience directory")
        produced = entries[0]
        if not produced.is_dir():
            raise ValueError("sandbox experience output is not a directory")
        for path in produced.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"sandbox experience contains a symlink: {path}")
        shutil.move(str(produced), str(experience_dir))
        shutil.rmtree(output_dir)
        return result

    return research


def make_inspect_evolution_researcher(
    *,
    image: str,
    model_name: str,
    proposal_id: str,
    version: str,
    relay_config: RelayConfig,
    parent_version: str | None = None,
    timeout_seconds: int = 900,
    cpus: float = 4.0,
    memory: str = "16g",
    pids_limit: int = 128,
) -> Callable[[Path, Path], SandboxResult]:
    """Create a complete isolated Inspect-backed content evolution callback."""
    from .inspect_evolution import make_inspect_evolution_command

    command = make_inspect_evolution_command(
        model_name=model_name,
        proposal_id=proposal_id,
        version=version,
        parent_version=parent_version,
    )
    return make_docker_researcher(
        image=image,
        command=command,
        relay_config=relay_config,
        timeout_seconds=timeout_seconds,
        cpus=cpus,
        memory=memory,
        pids_limit=pids_limit,
    )


__all__ = ["make_docker_researcher", "make_inspect_evolution_researcher"]
