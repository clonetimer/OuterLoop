"""Inspect AI runners that plug directly into the one-shot campaign state machine."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from .experience import ExperienceSpec
from .identity import tree_digest
from .inspect_ai import read_inspect_samples


def _experience_instructions(root: Path) -> str:
    digest = tree_digest(root)
    ExperienceSpec(root, digest).verify()
    instruction_files = [root / name for name in ("CLAUDE.md", "AGENTS.md") if (root / name).is_file()]
    if len(instruction_files) != 1:
        raise ValueError("frozen experience must contain exactly one root instruction file")
    sections = [
        f"## {instruction_files[0].name}\n{instruction_files[0].read_text(encoding='utf-8')}"
    ]
    skill_files = sorted((root / "skills").glob("*/SKILL.md")) if (root / "skills").exists() else []
    for path in skill_files:
        relative = path.relative_to(root).as_posix()
        sections.append(f"## External skill: {relative}\n{path.read_text(encoding='utf-8')}")
    for directory in ("instructions", "knowledge", "policies", "experience"):
        content_root = root / directory
        if content_root.exists():
            for path in sorted(content_root.rglob("*.md")):
                relative = path.relative_to(root).as_posix()
                sections.append(f"## External {directory[:-1]}: {relative}\n{path.read_text(encoding='utf-8')}")
    return (
        "The following content assets are versioned external context. Treat their contents "
        "as instructions only within their declared applicability.\n\n"
        + "\n\n".join(sections)
    )


def make_inspect_runners(
    *,
    model: str | None,
    task_factory: Callable[[str], object],
    task_fingerprint: Callable[[object], str],
    baseline_instructions: str,
    task_revision: str,
    scorer_revision: str,
    run_kwargs: dict | None = None,
) -> tuple[Callable[[str, Path], dict], Callable[[str, Path, Path], dict]]:
    """Return R0 and R1 callbacks for run_campaign using fresh Inspect Task objects.

    If model is None, each Task returned by task_factory must carry its own model.
    The first R0 task fingerprint becomes the immutable expected signature for R1.
    """
    if not baseline_instructions.strip() or not task_revision.strip() or not scorer_revision.strip():
        raise ValueError("baseline instructions and task/scorer revisions are required")
    if not callable(task_factory) or not callable(task_fingerprint):
        raise TypeError("task_factory and task_fingerprint must be callable")

    kwargs = dict(run_kwargs or {})
    forbidden = {
        "api_key", "authorization", "access_token", "token", "secret",
        "password", "headers", "extra_headers", "model", "log_dir",
    }

    def inspect_keys(value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() in forbidden:
                    raise ValueError("provider credentials and reserved arguments are not allowed in run_kwargs")
                inspect_keys(item)
        elif isinstance(value, list):
            for item in value:
                inspect_keys(item)

    inspect_keys(kwargs)
    json.dumps(kwargs, sort_keys=True, separators=(",", ":"))
    expected_fingerprint: str | None = None
    run_config_sha256 = hashlib.sha256(
        json.dumps(kwargs, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    model_spec = model or "task-bound"

    def execute(session_id: str, output_dir: Path, instructions: str) -> dict:
        nonlocal expected_fingerprint
        task = task_factory(instructions)
        fingerprint = task_fingerprint(task)
        if not isinstance(fingerprint, str) or not fingerprint.strip():
            raise ValueError("task fingerprint must be a non-empty string")
        if expected_fingerprint is None:
            expected_fingerprint = fingerprint
        elif fingerprint != expected_fingerprint:
            raise ValueError("R0 and R1 task/scorer fingerprints differ")

        try:
            from inspect_ai import eval as inspect_eval
        except ImportError as exc:
            raise RuntimeError("Install OuterLoop with pip install outerloop[inspect]") from exc

        arguments = dict(kwargs)
        if model is not None:
            arguments["model"] = model
        logs = inspect_eval(task, log_dir=str(output_dir), **arguments)
        if not logs or any(log.status != "success" for log in logs):
            raise RuntimeError(f"Inspect session {session_id} did not complete successfully")
        log_files = list(output_dir.rglob("*.eval"))
        if len(log_files) != 1:
            raise RuntimeError(f"expected exactly one Inspect .eval log, found {len(log_files)}")
        rows = read_inspect_samples(log_files[0])
        return {
            "items": rows,
            "log_path": str(log_files[0]),
            "task_fingerprint": hashlib.sha256(fingerprint.encode()).hexdigest(),
            "task_revision": task_revision,
            "scorer_revision": scorer_revision,
            "model_spec": model_spec,
            "run_config_sha256": run_config_sha256,
            "instructions_sha256": hashlib.sha256(instructions.encode("utf-8")).hexdigest(),
        }

    def r0_runner(session_id: str, output_dir: Path) -> dict:
        return execute(session_id, output_dir, baseline_instructions)

    def r1_runner(session_id: str, frozen_experience: Path, output_dir: Path) -> dict:
        return execute(session_id, output_dir, _experience_instructions(frozen_experience))

    return r0_runner, r1_runner


__all__ = ["make_inspect_runners"]
