import json
import sys

import pytest

from outerloop import EvidenceSnapshot, SandboxResult, run_campaign
from outerloop.cli import main
from outerloop.experience_review import _inventory, review_experience
from outerloop.identity import sha256_bytes, tree_digest
from outerloop.inspect_evolution import run_evolution
from outerloop.inspect_runtime import _experience_instructions


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    """Produce sealed, on-disk campaign records using only an offline proposal generator."""
    source = tmp_path / "trace"
    source.mkdir()
    (source / "trace.txt").write_text("Missed preflight.", encoding="utf-8")

    def build(version, parent=None, *, score=1.0, files=None, model="mockllm/offline"):
        root = tmp_path / version
        assets = [
            {
                "asset_id": "root",
                "kind": "instructions",
                "path": "AGENTS.md",
                "content": "请核实证据。",
                "applicability": "general",
            }
        ]
        for index, (path, content) in enumerate((files or {}).items()):
            assets.append(
                {
                    "asset_id": f"asset-{index}",
                    "kind": "experience",
                    "path": path,
                    "content": content,
                    "applicability": "general",
                }
            )
        monkeypatch.setattr(
            "outerloop.inspect_evolution._relay_generator",
            lambda *_: lambda prompt: json.dumps({"assets": assets}),
        )

        def evidence(source_run, destination, r0):
            snapshot = EvidenceSnapshot(source_run, destination)
            snapshot.add_file(source_run / "trace.txt", "trace.txt", required=True)
            return snapshot.freeze(
                source_run_id=r0.session_id, task_revision="t", gold_excluded=True
            )

        def researcher(evidence_dir, experience_dir):
            run_evolution(
                model_name=model,
                proposal_id=f"candidate-{version}",
                version=version,
                evidence_dir=evidence_dir,
                output_dir=experience_dir,
                parent_version=parent,
            )
            return SandboxResult(
                image="sha256:" + "a" * 64,
                exit_code=0,
                timed_out=False,
                stdout="",
                stderr="",
                evidence_tree_sha256=tree_digest(evidence_dir),
                duration_seconds=0.01,
            )

        def result(value, instructions):
            return {
                "items": [
                    {"item_id": "old", "score": value, "critical": True},
                    {"item_id": "new", "score": 1.0 - value},
                ],
                "model_spec": model,
                "task_revision": "t",
                "scorer_revision": "s",
                "run_config_sha256": "e" * 64,
                "task_fingerprint": "f" * 64,
                "instructions_sha256": sha256_bytes(instructions.encode("utf-8")),
            }

        run_campaign(
            root,
            source_run=source,
            r0_runner=lambda *_: result(0.5, "baseline"),
            evidence_builder=evidence,
            researcher=researcher,
            r1_runner=lambda session, package, output: result(
                score, _experience_instructions(package)
            ),
        )
        return root

    return build


def test_review_finds_copies_edits_and_removals_without_exposing_text(campaign):
    first = campaign("v1", files={"experience/old.md": "secret", "experience/a.md": "original"})
    latest = campaign("v2", "v1", files={"experience/a.md": "secret", "experience/b.md": "secret"})
    before = [tree_digest(root) for root in (first, latest)]
    report = review_experience([first, latest], max_context_bytes=1000)
    digest = sha256_bytes(b"secret")
    assert report["changed_paths"] == ["experience/a.md"]
    assert report["removed_paths"] == ["experience/old.md"]
    assert report["duplicate_groups"][digest] == ["experience/a.md", "experience/b.md"]
    assert report["historical_reuse"][digest]["previous"] == [
        {"version": "v1", "path": "experience/old.md"}
    ]
    assert "secret" not in json.dumps(report)
    assert report["retention"] is None and report["review_required"]
    assert [tree_digest(root) for root in (first, latest)] == before
    assert report == review_experience([first, latest], max_context_bytes=1000)


def test_budget_counts_rendered_utf8_not_metadata_or_ancestral_storage(campaign):
    old = campaign("old")
    new = campaign("new", "old")
    budget = len(_experience_instructions(new / "frozen_experience").encode("utf-8"))
    report = review_experience([old, new], max_context_bytes=budget)
    assert not report["review_required"]
    assert report["generations"][-1]["context_bytes"] == budget
    assert report["historical_reuse"]
    excess = review_experience([new], max_context_bytes=budget - 1)
    assert excess["excess_bytes"] == 1
    assert excess["review_reasons"] == ["context_budget_exceeded"]


@pytest.mark.parametrize("limit", [True, 0, -2, 3.5])
def test_budget_rejects_invalid_limits(limit):
    with pytest.raises(ValueError, match="positive integer"):
        review_experience([], max_context_bytes=limit)


def test_retention_detects_old_critical_loss_despite_flat_mean_and_recent_gain(campaign):
    roots = [campaign("v1"), campaign("v2", "v1", score=0.4), campaign("v3", "v2", score=0.6)]
    report = review_experience(roots, max_context_bytes=1000, check_retention=True)
    first, previous = report["retention"]
    assert first["reference_version"] == "v1" and first["critical_regressions"] == 1
    assert first["n_pairs"] == 2 and first["mean_delta"] == pytest.approx(0)
    assert first["declines"] == [{"item_id": "old", "delta": -0.4, "critical": True}]
    assert previous["critical_regressions"] == 0
    assert report["review_reasons"] == ["historical_regression"]


def test_missing_lineage_and_changed_model_block_review(campaign):
    old = campaign("v1")
    other = campaign("v2", "v1", model="another")
    latest = campaign("v3", "v2")
    with pytest.raises(ValueError, match="parent_version"):
        review_experience([old, latest], max_context_bytes=1000)
    with pytest.raises(ValueError, match="model_spec"):
        review_experience([old, other], max_context_bytes=1000, check_retention=True)
    with pytest.raises(ValueError, match="two generations"):
        review_experience([old], max_context_bytes=1000, check_retention=True)


@pytest.mark.parametrize(
    "problem", ["missing", "duplicate", "wrong_ids", "boolean", "summary", "context"]
)
def test_invalid_history_cannot_clear_review(campaign, problem):
    old = campaign("v1")
    new = campaign("v2", "v1")
    state_file = new / "campaign-state.json"
    state = json.loads(state_file.read_text())
    items = state["paired_report"]["per_item"]
    if problem == "missing":
        items.pop()
    elif problem == "duplicate":
        items[1]["item_id"] = items[0]["item_id"]
    elif problem == "wrong_ids":
        items[1]["item_id"] = "different"
    elif problem == "boolean":
        items[0]["with"] = True
    elif problem == "summary":
        items[0]["with"] = 0.25
    else:
        state["r1"]["instructions_sha256"] = "0" * 64
    state_file.write_text(json.dumps(state))
    with pytest.raises(ValueError):
        review_experience([old, new], max_context_bytes=1000, check_retention=True)


def test_host_seal_is_checked_against_frozen_tree(campaign):
    root = campaign("v1")
    asset = root / "frozen_experience" / "AGENTS.md"
    asset.chmod(0o644)
    asset.write_text("replaced")
    with pytest.raises(ValueError, match="seal"):
        review_experience([root], max_context_bytes=1000)


def test_cli_protects_campaign_and_prior_outputs(campaign, tmp_path, monkeypatch):
    directory = campaign("v1")

    def invoke(output, budget=1000):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "outerloop",
                "experience-review",
                "--campaigns",
                str(directory),
                "--max-context-bytes",
                str(budget),
                "--output",
                str(output),
            ],
        )
        return main()

    assert invoke(directory / "nested/review.json") == 3
    assert not (directory / "nested").exists()
    report = tmp_path / "report.json"
    assert invoke(report) == 0
    assert invoke(report, 1) == 3
    assert json.loads(report.read_text())["review_required"] is False
    assert invoke(tmp_path / "large.json", 1) == 3
    assert json.loads((tmp_path / "large.json").read_text())["review_required"] is True


def test_inventory_matches_inspect_injected_files(tmp_path):
    included = {
        "CLAUDE.md",
        "skills/safety/SKILL.md",
        "instructions/x.md",
        "knowledge/nested/k.md",
        "policies/p.md",
        "experience/e.md",
    }
    ignored = {"metadata/notes.md", "experience/readme.txt", "skills/safety/snippet.md"}
    for name in included | ignored:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(f"asset:{name}")
    payload = _experience_instructions(tmp_path)
    assert set(_inventory(tmp_path)) == included
    assert all(f"asset:{name}" in payload for name in included)
    assert all(f"asset:{name}" not in payload for name in ignored)


def test_reintroducing_a_removed_path_is_flagged(campaign):
    path = "experience/removed.md"
    generations = [
        campaign("v1", files={path: "first"}),
        campaign("v2", "v1"),
        campaign("v3", "v2", files={path: "reintroduced"}),
    ]
    report = review_experience(generations, max_context_bytes=1000)
    assert report["restored_paths"] == [path]
    assert report["review_reasons"] == ["restored_paths"]
