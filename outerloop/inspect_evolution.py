"""Run evidence-grounded Inspect content evolution inside the isolated container."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from .content import AssetKind
from .evidence import load_evidence_snapshot
from .experience import ExperienceSpec
from .identity import safe_relative, tree_digest
from .proposal import propose_content


def _relay_generator(model_name: str, base_url: str):
    parsed = urlsplit(base_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.port != 8765
        or parsed.path not in ("", "/v1")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Inspect evolution must use the isolated loopback model relay")

    def generate(prompt: str) -> str:
        async def request() -> str:
            try:
                from inspect_ai.model import get_model
            except ImportError as exc:
                raise RuntimeError("The evolution image must install outerloop[inspect]") from exc
            model_args = {
                "base_url": base_url,
                "api_key": "outerloop-relay-placeholder",
                "max_retries": 0,
                "timeout": 15,
            }
            if model_name.startswith("anthropic/"):
                model_args["streaming"] = False
            async with get_model(model_name, memoize=False, **model_args) as model:
                output = await model.generate(prompt)
                return output.completion

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(request())
        raise RuntimeError("Inspect evolution CLI cannot run inside an active event loop")

    return generate


def run_evolution(
    *,
    model_name: str,
    proposal_id: str,
    version: str,
    evidence_dir: str | Path,
    output_dir: str | Path,
    parent_version: str | None = None,
) -> dict:
    """Generate a candidate using the host relay and materialize an ExperienceSpec package."""
    relay_url = os.environ.get("REMOTE_PROXY", "")
    generator = _relay_generator(model_name, relay_url)
    _manifest, evidence, _tree_hash = load_evidence_snapshot(
        evidence_dir,
        require_gold_excluded=True,
    )
    current_content = {}
    for path, text in evidence.items():
        prefix = "current_content/"
        if path.startswith(prefix):
            relative = safe_relative(path[len(prefix):])
            current_content[relative.as_posix()] = text

    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise ValueError("experience output directory must be new")
    candidate = output.parent / f".{output.name}-candidate"
    if candidate.exists() or candidate.is_symlink():
        raise ValueError("candidate staging directory must be new")

    proposal = propose_content(
        proposal_id=proposal_id,
        version=version,
        evidence_dir=evidence_dir,
        destination=candidate,
        generator=generator,
        current_content=current_content,
        parent_version=parent_version,
    )
    try:
        instruction_assets = [
            asset for asset in proposal.assets if asset.kind == AssetKind.INSTRUCTIONS
        ]
        if len(instruction_assets) != 1:
            raise ValueError("candidate must contain exactly one root instruction asset")
        output.mkdir(parents=True)
        for asset in proposal.assets:
            relative = safe_relative(asset.path)
            source = candidate / relative
            destination = output / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)

        metadata = output / "metadata"
        metadata.mkdir()
        shutil.copyfile(candidate / "proposal.json", metadata / "proposal.json")
        digest = tree_digest(output)
        summary = ExperienceSpec(output, digest).verify()
        return {
            "proposal_id": proposal.proposal_id,
            "version": proposal.version,
            "parent_version": proposal.parent_version,
            "experience_tree_sha256": digest,
            "experience_files": summary["files"],
            "experience_bytes": summary["bytes"],
            "evidence_tree_sha256": tree_digest(evidence_dir),
            "status": "candidate_not_approved",
        }
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(candidate, ignore_errors=True)


def make_inspect_evolution_command(
    *,
    model_name: str,
    proposal_id: str,
    version: str,
    evidence_dir: str = "/evidence",
    output_dir: str = "/output/experience",
    parent_version: str | None = None,
) -> list[str]:
    """Build argv for make_docker_researcher; no credentials are embedded."""
    if not model_name.strip() or not proposal_id.strip() or not version.strip():
        raise ValueError("model name, proposal ID, and version are required")
    command = [
        "python",
        "-m",
        "outerloop.inspect_evolution",
        "--model",
        model_name,
        "--proposal-id",
        proposal_id,
        "--version",
        version,
        "--evidence-dir",
        evidence_dir,
        "--output-dir",
        output_dir,
    ]
    if parent_version is not None:
        command.extend(["--parent-version", parent_version])
    return command


def main() -> int:
    parser = argparse.ArgumentParser(prog="outerloop-inspect-evolve")
    parser.add_argument("--model", required=True)
    parser.add_argument("--proposal-id", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--evidence-dir", default="/evidence")
    parser.add_argument("--output-dir", default="/output/experience")
    parser.add_argument("--parent-version", default=None)
    args = parser.parse_args()
    result = run_evolution(
        model_name=args.model,
        proposal_id=args.proposal_id,
        version=args.version,
        evidence_dir=args.evidence_dir,
        output_dir=args.output_dir,
        parent_version=args.parent_version,
    )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
