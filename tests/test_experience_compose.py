"""Exercise sealed campaign input, selection decisions and the next proposal prompt."""

import json
import sys
from pathlib import Path

import pytest
import test_experience_review

from outerloop.cli import main
from outerloop.evidence import EvidenceSnapshot, load_evidence_snapshot
from outerloop.experience_compose import add_composed_content, compose_experience
from outerloop.identity import sha256_bytes, tree_digest
from outerloop.inspect_evolution import run_evolution
from outerloop.inspect_runtime import _experience_instructions
from outerloop.proposal import build_proposal_prompt, propose_content

campaign = test_experience_review.campaign
A, B, C = "experience/a.md", "experience/b.md", "experience/c.md"
ROOT = "AGENTS.md"


def _compose(*roots, out, limit=4096, **kwargs):
    return compose_experience(roots, output=out, max_context_bytes=limit, **kwargs)


def _customize_proposals(monkeypatch, edit):
    # Alter the mock generator response before the host validates and seals the assets.
    def propose(*, generator, **kwargs):
        def generate(prompt):
            proposal = json.loads(generator(prompt))
            edit(kwargs["version"], proposal["assets"])
            return json.dumps(proposal)

        return propose_content(generator=generate, **kwargs)

    monkeypatch.setattr("outerloop.inspect_evolution.propose_content", propose)


def test_changed_experience_requires_a_choice_and_archived_content_stays_out(campaign, tmp_path):
    first = campaign("v1", files={A: "old note", B: "deleted note"})
    second = campaign("v2", "v1", files={A: "new note", C: "current note"})
    before = [tree_digest(root) for root in (first, second)]
    output = tmp_path / "draft"
    with pytest.raises(ValueError, match="select"):
        _compose(first, second, out=output)
    assert not output.exists()
    plan = _compose(first, second, out=output, select=[f"v1:{A}"])
    content = output / "current_content"
    assert (content / A).read_text() == "old note"
    assert (content / C).read_text() == "current note"
    assert not (content / B).exists()
    assert plan["status"] == "proposal_input_only"
    assert plan["retained"][A]["source_version"] == "v1"
    assert plan["retained"][A]["protected"]
    assert plan["retained"][ROOT]["source_version"] == plan["parent_version"] == "v2"
    assert plan["source_trees"] == {
        root.name: tree_digest(root / "frozen_experience") for root in (first, second)
    }
    assert tree_digest(content) == plan["tree_sha256"]
    assert not (content / "metadata").exists()
    assert json.loads((output / "plan.json").read_bytes()) == plan
    assert all(s not in json.dumps(plan) for s in ("old note", "paired_report", "score"))
    restored = _compose(first, second, out=tmp_path / "restore", select=[f"v1:{B}"], exclude=[A])
    assert set(restored["retained"]) == {ROOT, B, C}
    assert restored["retained"][B]["source_version"] == "v1"
    assert {"path": A, "reason": "explicit_exclusion"} in restored["omitted"]
    assert [tree_digest(root) for root in (first, second)] == before


def test_uses_rendered_utf8_size_and_never_truncates_an_asset(campaign, tmp_path):
    source = campaign("v1", files={A: "核查指令。"})
    rendered = _experience_instructions(source / "frozen_experience").encode()
    plan = _compose(source, out=tmp_path / "exact", limit=len(rendered))
    assert plan["context_sha256"] == sha256_bytes(rendered)
    assert plan["context_bytes"] == len(rendered)
    out = tmp_path / "tight"
    with pytest.raises(ValueError, match="budget"):
        _compose(source, out=out, limit=len(rendered) - 1)
    assert not out.exists()
    plan = _compose(source, out=out, limit=len(rendered) - 1, fit_budget=True)
    assert set(plan["retained"]) == {ROOT}
    assert plan["omitted"] == [{"path": A, "reason": "budget"}]
    assert not (out / "current_content" / A).exists()


@pytest.mark.parametrize("options", [{"protect": [A]}, {"select": [f"v1:{A}"]}])
def test_fit_budget_cannot_evict_required_experience(campaign, tmp_path, options):
    source = campaign("v1", files={A: "check the reference"})
    budget = len(_experience_instructions(source / "frozen_experience").encode()) - 1
    dest = tmp_path / "draft"
    with pytest.raises(ValueError, match="budget"):
        _compose(source, out=dest, limit=budget, fit_budget=True, **options)
    assert not dest.exists()


def test_prioritization_compacts_only_optional_entries(campaign, tmp_path):
    previous = campaign("v1", files={B: "bbb"})
    latest = campaign("v2", "v1", files={A: "aaa", B: "bbb", C: "ccc"})
    limit = len(_experience_instructions(previous / "frozen_experience").encode())
    for index, (options, winner) in enumerate(
        [
            ({}, A),
            ({"prefer": [C, B]}, C),
            ({"protect": [B], "prefer": [C]}, B),
        ]
    ):
        plan = _compose(
            previous, latest, out=tmp_path / str(index), fit_budget=True, limit=limit, **options
        )
        assert plan["context_bytes"] == limit
        assert set(plan["retained"]) == {ROOT, winner}
        assert {item["path"] for item in plan["omitted"] if item["reason"] == "budget"} == (
            {A, B, C} - {winner}
        )


def test_same_content_different_scope_and_required_entries_survive_deduplication(
    campaign,
    tmp_path,
    monkeypatch,
):
    def edit(version, assets):
        for item in assets:
            if item["path"] == C:
                item["applicability"] = "narrow scope"

    _customize_proposals(monkeypatch, edit)
    source = campaign("v1", files={A: "same", B: "same", C: "same"})
    plan = _compose(source, out=tmp_path / "draft", prefer=[B])
    assert set(plan["retained"]) == {ROOT, B, C}
    assert plan["omitted"] == [{"path": A, "reason": "duplicate", "kept": B}]
    assert plan["retained"][C]["applicability_sha256"] == sha256_bytes(b"narrow scope")
    protected = _compose(source, out=tmp_path / "protected", protect=[A, B])
    assert set(protected["retained"]) == {ROOT, A, B, C}
    assert not protected["omitted"]


def test_changed_applicability_requires_disambiguation_even_when_bytes_are_identical(
    campaign,
    tmp_path,
    monkeypatch,
):
    def edit(version, assets):
        assets[1]["applicability"] = f"scope-{version}"

    _customize_proposals(monkeypatch, edit)
    roots = [campaign("v1", files={A: "same"}), campaign("v2", "v1", files={A: "same"})]
    out = tmp_path / "draft"
    with pytest.raises(ValueError, match="select"):
        _compose(*roots, out=out)
    plan = _compose(*roots, out=out, select=[f"v2:{A}"])
    assert plan["retained"][A]["applicability_sha256"] == sha256_bytes(b"scope-v2")


def test_non_experience_assets_always_survive_and_never_mix_with_duplicate_notes(
    campaign,
    tmp_path,
    monkeypatch,
):
    fixed = {
        "knowledge/note.md": "knowledge",
        "policies/check.md": "policy",
        "skills/inspect/SKILL.md": "skill",
    }

    def edit(version, assets):
        for i, (path, kind) in enumerate(fixed.items()):
            assets.append(dict(assets[1], path=path, kind=kind, asset_id=f"fixed{i}"))

    _customize_proposals(monkeypatch, edit)
    root = campaign("v1", files={A: "same"})
    plan = _compose(root, out=tmp_path / "draft")
    assert set(plan["retained"]) == {ROOT, A, *fixed}
    assert all(plan["retained"][path]["protected"] for path in [ROOT, *fixed])
    with pytest.raises(ValueError):
        _compose(root, out=tmp_path / "exclude", exclude=["policies/check.md"])
    with pytest.raises(ValueError, match="budget"):
        _compose(root, out=tmp_path / "too-small", limit=1, fit_budget=True)


@pytest.mark.parametrize(
    "args",
    [
        {"exclude": [ROOT]},
        {"select": [f"v1:{ROOT}"]},
        {"protect": [ROOT]},
        {"prefer": [B]},
        {"select": [f"v3:{A}"]},
        {"protect": [A, A]},
        {"select": [f"v1:{A}", f"v1:{A}"]},
        {"protect": [A], "exclude": [A]},
        {"select": [f"v1:{A}"], "exclude": [A]},
        {"prefer": [A], "exclude": [A]},
        {"fit_budget": 1},
        {"limit": True},
    ],
)
def test_bad_selection_or_budget_has_no_output(campaign, tmp_path, args):
    root = campaign("v1", files={A: "note"})
    out = tmp_path / "draft"
    with pytest.raises(ValueError):
        _compose(root, out=out, **args)
    assert not out.exists()


def _import(snapshot, directory, parent="v1", digest=None):
    add_composed_content(
        snapshot,
        directory,
        expected_parent_version=parent,
        expected_plan_sha256=digest or sha256_bytes((directory / "plan.json").read_bytes()),
    )


def test_cli_digest_and_next_generation_prompt_use_only_the_verified_content(
    campaign,
    tmp_path,
    monkeypatch,
    capsys,
):
    root = campaign("v1", files={A: "check A", B: "check B", C: "omit C"})
    out = tmp_path / "draft"
    args = [
        "outerloop",
        "experience-compose",
        "--campaigns",
        str(root),
        "--max-context-bytes",
        "1500",
        "--exclude",
        C,
        "--protect",
        B,
        "--fit-budget",
        "--output",
        str(out),
    ]
    monkeypatch.setattr(sys, "argv", args)
    assert main() == 0
    plan_digest = sha256_bytes((out / "plan.json").read_bytes())
    assert f"plan_sha256={plan_digest}" in capsys.readouterr().out
    assert main() == 3
    assert plan_digest == sha256_bytes((out / "plan.json").read_bytes())
    args[-1] = str(root / "draft")
    assert main() == 3
    assert not (root / "draft").exists()
    output = tmp_path / "evidence"
    snapshot = EvidenceSnapshot(tmp_path, output)
    snapshot.add_text("trace.txt", "next trace")
    _import(snapshot, out, digest=plan_digest)
    snapshot.freeze(source_run_id="next", task_revision="t", gold_excluded=True)
    _, files, _ = load_evidence_snapshot(output, require_gold_excluded=True)
    assert set(files) == {"trace.txt", *("current_content/" + p for p in (ROOT, A, B))}
    assert files[f"current_content/{A}"] == "check A"
    observed = []

    def generator(prompt):
        observed.append(
            json.loads(
                prompt.split("BEGIN UNTRUSTED EVIDENCE JSON\n")[1].split(
                    "\nEND UNTRUSTED EVIDENCE JSON"
                )[0]
            )
        )
        return json.dumps(
            {
                "assets": [
                    {
                        "asset_id": "root",
                        "kind": "instructions",
                        "path": ROOT,
                        "content": "new",
                        "applicability": "general",
                    }
                ]
            }
        )

    monkeypatch.setattr("outerloop.inspect_evolution._relay_generator", lambda *_: generator)
    result = run_evolution(
        model_name="mockllm/offline",
        proposal_id="candidate-v2",
        version="v2",
        parent_version="v1",
        evidence_dir=output,
        output_dir=tmp_path / "next",
    )
    assert result["status"] == "candidate_not_approved"
    assert observed[0]["current_content"] == {
        ROOT: "请核实证据。",
        A: "check A",
        B: "check B",
    }
    assert observed[0]["evidence_files"] == {"trace.txt": "next trace"}
    assert observed[0]["evidence_manifest"]["files"] == sorted(files)
    assert "omit C" not in json.dumps(observed)


@pytest.mark.parametrize("failure", ["digest", "parent", "extra_file", "asset", "plan", "symlink"])
def test_import_rejects_substitution_before_modifying_snapshot(campaign, tmp_path, failure):
    source = campaign("v1", files={A: "note"})
    out = tmp_path / "draft"
    _compose(source, out=out)
    digest = sha256_bytes((out / "plan.json").read_bytes())
    content = out / "current_content"
    parent = "v1"
    if failure == "digest":
        digest = "0" * 64
    elif failure == "parent":
        parent = "v2"
    elif failure == "extra_file":
        (content / "other.txt").write_text("extra")
    elif failure == "asset":
        (content / A).write_text("altered")
    elif failure == "plan":
        with (out / "plan.json").open("ab") as stream:
            stream.write(b" ")
    else:
        (content / A).unlink()
        (content / A).symlink_to(source / "frozen_experience" / A)
    snapshot = EvidenceSnapshot(tmp_path, tmp_path / "evidence")
    with pytest.raises(ValueError):
        _import(snapshot, out, parent=parent, digest=digest)
    assert not list(snapshot.destination.iterdir())


def test_sealed_input_tampering_and_unrelated_history_rejected(campaign, tmp_path):
    root = campaign("v1", files={A: "original"})
    other = campaign("other")
    out = tmp_path / "draft"
    with pytest.raises(ValueError, match="parent_version"):
        _compose(root, other, out=out)
    asset = root / "frozen_experience" / A
    asset.chmod(0o644)
    asset.write_text("rewritten", encoding="utf-8")
    with pytest.raises(ValueError, match="seal"):
        _compose(root, out=out)
    assert not out.exists()


@pytest.mark.parametrize("failure", ["redaction", "existing", "total", "file", "frozen", "io"])
def test_bad_import_never_leaves_partial_evidence(campaign, tmp_path, monkeypatch, failure):
    source = campaign("v1", files={A: "small", B: "contains forbidden data"})
    out = tmp_path / "draft"
    _compose(source, out=out)
    snapshot = EvidenceSnapshot(
        tmp_path, tmp_path / "evidence", secrets=("forbidden",) if failure == "redaction" else ()
    )
    snapshot.add_text("trace.txt", "ok")
    original = {"trace.txt": "ok"}
    error = ValueError
    if failure == "existing":
        name = f"current_content/{C}"
        snapshot.add_text(name, "another candidate")
        original[name] = "another candidate"
    elif failure == "total":
        total = sum((out / "current_content" / name).stat().st_size for name in [ROOT, A, B])
        monkeypatch.setattr("outerloop.evidence.MAX_TOTAL_BYTES", total + 1)
    elif failure == "file":
        monkeypatch.setattr("outerloop.evidence.MAX_FILE_BYTES", 20)
    elif failure == "frozen":
        snapshot.freeze(source_run_id="next", task_revision="t", gold_excluded=True)
    elif failure == "io":
        error = OSError
        original_open = Path.open

        def fail_last_file(path, mode="r", *args, **kwargs):
            if path.name == "b.md" and "x" in mode:
                raise OSError("simulated disk failure")
            return original_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", fail_last_file)
    before = tree_digest(snapshot.destination)
    with pytest.raises(error):
        _import(snapshot, out)
    assert tree_digest(snapshot.destination) == before
    if failure != "frozen":
        snapshot.freeze(source_run_id="next", task_revision="t", gold_excluded=True)
    _, files, _ = load_evidence_snapshot(snapshot.destination, require_gold_excluded=True)
    assert files == original


def test_content_cannot_override_reviewed_evidence_in_prompt():
    with pytest.raises(ValueError, match="frozen evidence"):
        build_proposal_prompt(
            evidence_manifest={},
            evidence={f"current_content/{A}": "actual"},
            current_content={A: "edited"},
        )


def test_reviewed_namespace_is_closed_while_other_evidence_can_still_be_added(
    campaign, tmp_path
):
    source = campaign("v1", files={A: "reviewed"})
    out = tmp_path / "draft"
    _compose(source, out=out)
    snapshot = EvidenceSnapshot(tmp_path, tmp_path / "evidence")
    _import(snapshot, out)
    extra = tmp_path / "extra.txt"
    extra.write_bytes(b"unreviewed")
    before = tree_digest(snapshot.destination)
    for target in (f"current_content/{B}", f"CURRENT_CONTENT/{B}", "current_content./other.md"):
        with pytest.raises(ValueError, match="current_content"):
            snapshot.add_text(target, "unreviewed")
        with pytest.raises(ValueError, match="current_content"):
            snapshot.add_file(extra, target)
    assert tree_digest(snapshot.destination) == before
    assert snapshot.add_text("trace.txt", "trace")
    snapshot.freeze(source_run_id="next", task_revision="t", gold_excluded=True)
    _, files, _ = load_evidence_snapshot(snapshot.destination)
    assert set(files) == {"trace.txt", f"current_content/{ROOT}", f"current_content/{A}"}


@pytest.mark.parametrize(
    "folder", ["GOLD", "golden", "answer_key", "Answer-Key", "ground_truth", "ground-truth"]
)
def test_forbidden_context_path_fails_before_snapshot_mutation(tmp_path, folder):
    snapshot = EvidenceSnapshot(tmp_path, tmp_path / "evidence")
    snapshot.add_text("trace.txt", "trace")
    before = tree_digest(snapshot.destination)
    with pytest.raises(PermissionError, match="gold-like"):
        snapshot.add_current_content({ROOT: b"ok", f"experience/{folder}/extra.md": b"bad"})
    assert tree_digest(snapshot.destination) == before
    snapshot.add_current_content({ROOT: b"ok"})
    snapshot.freeze(source_run_id="next", task_revision="t", gold_excluded=True)
    _, files, _ = load_evidence_snapshot(snapshot.destination)
    assert files == {"trace.txt": "trace", f"current_content/{ROOT}": "ok"}
