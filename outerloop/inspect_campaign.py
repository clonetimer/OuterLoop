"""Fresh-session R0/R1 paired campaign orchestration for Inspect AI."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from .inspect_ai import read_inspect_samples
from .paired import compare_rows


def run_paired_inspect(
    *,
    model: str,
    task_factory: Callable[[str], object],
    task_fingerprint: Callable[[object], str],
    baseline_instructions: str,
    candidate_instructions: str,
    task_revision: str,
    scorer_revision: str,
    output_dir: str | Path,
    run_kwargs: dict | None = None,
) -> dict:
    """Run R0 and R1 as separate Inspect evaluations with the same frozen config.

    task_factory must construct a fresh Inspect Task for each instruction asset.
    Model credentials must be supplied through the provider's environment, not
    run_kwargs or the model string.
    """
    if not model.strip() or not task_revision.strip() or not scorer_revision.strip():
        raise ValueError("model, task_revision, and scorer_revision are required")
    if not baseline_instructions.strip() or not candidate_instructions.strip():
        raise ValueError("both baseline and candidate instructions are required")
    destination = Path(output_dir)
    if destination.exists():
        raise ValueError("campaign output_dir must not already exist")

    kwargs = dict(run_kwargs or {})
    forbidden = {
        "api_key", "authorization", "access_token", "token", "secret",
        "password", "headers", "extra_headers", "model", "log_dir",
    }

    def inspect_keys(value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() in forbidden:
                    raise ValueError("credentials must be provided through environment variables")
                inspect_keys(item)
        elif isinstance(value, list):
            for item in value:
                inspect_keys(item)

    inspect_keys(kwargs)
    try:
        config_text = json.dumps(kwargs, sort_keys=True, separators=(",", ":"))
    except TypeError as exc:
        raise ValueError("run_kwargs must be JSON-serializable for reproducible provenance") from exc

    if not callable(task_fingerprint):
        raise TypeError("task_fingerprint callback is required to attest fixed task/scorer configuration")
    task_r0 = task_factory(baseline_instructions)
    task_r1 = task_factory(candidate_instructions)
    if task_r0 is task_r1:
        raise ValueError("task_factory must return a fresh Task for each campaign arm")
    fingerprint_r0 = task_fingerprint(task_r0)
    fingerprint_r1 = task_fingerprint(task_r1)
    if not isinstance(fingerprint_r0, str) or not fingerprint_r0.strip():
        raise ValueError("R0 task fingerprint must be a non-empty string")
    if fingerprint_r0 != fingerprint_r1:
        raise ValueError("R0 and R1 task/scorer fingerprints differ; paired campaign is invalid")

    destination.mkdir(parents=True)
    arms: dict[str, dict] = {}
    for arm, task in (("R0", task_r0), ("R1", task_r1)):
        arm_dir = destination / arm
        arm_dir.mkdir()
        try:
            from inspect_ai import eval as inspect_eval
        except ImportError as exc:
            raise RuntimeError("Install OuterLoop with pip install outerloop[inspect]") from exc

        logs = inspect_eval(
            task,
            model=model,
            log_dir=str(arm_dir),
            **kwargs,
        )
        if not logs or any(log.status != "success" for log in logs):
            raise RuntimeError(f"{arm} Inspect evaluation did not complete successfully")
        log_files = list(arm_dir.rglob("*.eval")) + list(arm_dir.rglob("*.json"))
        if len(log_files) != 1:
            raise RuntimeError(f"{arm} expected exactly one Inspect log, found {len(log_files)}")
        rows = read_inspect_samples(log_files[0])
        arms[arm] = {
            "log": str(log_files[0].relative_to(destination)),
            "scores": rows,
        }

    report = compare_rows(arms["R1"]["scores"], arms["R0"]["scores"])
    record = {
        "schema_version": 1,
        "model": model,
        "task_revision": task_revision,
        "scorer_revision": scorer_revision,
        "task_fingerprint_sha256": hashlib.sha256(fingerprint_r0.encode()).hexdigest(),
        "run_kwargs_sha256": hashlib.sha256(config_text.encode()).hexdigest(),
        "baseline_instructions_sha256": hashlib.sha256(baseline_instructions.encode()).hexdigest(),
        "candidate_instructions_sha256": hashlib.sha256(candidate_instructions.encode()).hexdigest(),
        "arms": {
            arm: {"log": data["log"], "n_samples": len(data["scores"])}
            for arm, data in arms.items()
        },
        "paired_report": asdict(report),
    }
    (destination / "campaign.json").write_text(
        json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return {"campaign_dir": str(destination.resolve()), "record": record, "report": report}
