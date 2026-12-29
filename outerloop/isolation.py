"""Contract checks for isolated evolution jobs; not a live Docker runtime probe."""

from __future__ import annotations

from pathlib import Path


def check_isolation(job: dict, task_toml: str) -> list[str]:
    """Return contract violations; an empty list means the job is admissible by policy."""
    problems: list[str] = []
    environment = job.get("environment", {})
    verifier = job.get("verifier", {})

    if "no-network" not in task_toml or 'network_mode = "no-network"' not in task_toml:
        problems.append("task.toml lacks no-network for both agent and environment")
    if "gpus = 0" not in task_toml:
        problems.append("task.toml does not pin gpus = 0")
    if "cpus = 4" not in task_toml or "memory_mb = 16384" not in task_toml:
        problems.append("task.toml resource limits are missing")
    if "disable = true" not in task_toml:
        problems.append("evolution task must not run a verifier")
    if verifier.get("disable") is not True:
        problems.append("job verifier must be disabled")
    if job.get("n_attempts") != 1 or job.get("n_concurrent_trials") != 1:
        problems.append("evolution must run exactly one attempt and one trial")

    mounts = environment.get("mounts", [])
    evidence_mounts = [mount for mount in mounts if mount.get("target") == "/evidence"]
    if len(evidence_mounts) != 1 or not evidence_mounts[0].get("read_only"):
        problems.append("evidence mount must be a single read-only bind at /evidence")
    else:
        source = evidence_mounts[0].get("source", "")
        if not source or not Path(source).is_dir():
            problems.append("evidence mount source is not a directory")

    gateways = [mount for mount in mounts if mount.get("target") == "/run/model-api"]
    if len(gateways) > 1:
        problems.append("more than one model gateway mount")
    if gateways and not gateways[0].get("read_only"):
        problems.append("model gateway mount must be read-only")

    agents = job.get("agents", [])
    if len(agents) != 1:
        problems.append("exactly one frozen research agent is allowed")
    else:
        agent = agents[0]
        if not str(agent.get("base_url", "")).startswith("http://127.0.0.1:8765"):
            problems.append("agent is not pointed at the single local model outlet")
        if agent.get("kwargs", {}).get("disable_web_search") is not True:
            problems.append("agent must have web search disabled")
    return problems


def require_isolation(job: dict, task_toml: str) -> None:
    problems = check_isolation(job, task_toml)
    if problems:
        raise ValueError("isolation invariants violated: " + "; ".join(problems))
