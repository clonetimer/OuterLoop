"""Offline workbench edits are reviewable deltas, never mutations of evaluated inputs."""

import json
from pathlib import Path

import pytest
import test_experience_review

from outerloop.identity import sha256_bytes, tree_digest
from outerloop.inspect_runtime import _experience_instructions
from outerloop.lesson_draft import (
    lesson_inventory,
    load_reviewed_revision,
    load_revision,
    preview_revision,
    save_revision,
)

campaign = test_experience_review.campaign
POLICY = (Path(__file__).parents[1] / "outerloop/lesson_policy.json").read_bytes()
A, B = "experience/a.md", "experience/b.md"
OLD, NEW = "检查时间戳", "请核对遥测时间戳。"
PRIVATE = "不应随修订单元导出的经验，标明证据缺口。"


def _tree(root):
    return tree_digest(root / "frozen_experience")


def _options(root):
    return {
        "expected_tree_sha256": _tree(root),
        "path": A,
        "expected_sha256": sha256_bytes(OLD.encode()),
        "text": NEW,
        "policy": POLICY,
        "max_context_bytes": 1536,
    }


@pytest.fixture
def source(campaign):
    return campaign("v4", "v3", files={A: OLD, B: PRIVATE})


def _save(source, output):
    options = _options(source)
    preview = preview_revision(source, **options)
    saved = save_revision(
        source, output=output, expected_preview_sha256=preview["preview_sha256"], **options
    )
    return {
        "policy": options["policy"],
        "max_context_bytes": options["max_context_bytes"],
        "expected_tree_sha256": options["expected_tree_sha256"],
        "expected_draft_sha256": saved["draft_sha256"],
    }


def test_inventory_reports_changes_without_touching_scores(campaign):
    c, d = "experience/c.md", "experience/d.md"
    previous = campaign("v1", files={A: OLD, B: "check timestamps", c: "removed"})
    current = campaign("v2", "v1", files={A: NEW, B: "check timestamps", d: "added"})
    # The caller provides the trusted tree digests. No evaluation data is needed here.
    (current / "campaign-state.json").write_bytes(b"must not be opened")
    before = tree_digest(current), tree_digest(previous)
    data = lesson_inventory(
        current,
        expected_tree_sha256=_tree(current),
        previous=previous,
        previous_tree_sha256=_tree(previous),
    )
    assert data["version"] == "v2" and data["parent_version"] == "v1"
    lessons = {x["path"]: x for x in data["lessons"]}
    assert {p: x["change"] for p, x in lessons.items()} == {
        A: "modified",
        B: "unchanged",
        c: "removed",
        d: "added",
    }
    assert lessons[c]["text"] is None and lessons[c]["sha256"] is None
    assert lessons[c]["previous_text"] == "removed"
    assert lessons[d]["previous_sha256"] is None
    assert not lessons[B]["diff"]
    assert f"-{OLD}" in lessons[A]["diff"] and f"+{NEW}" in lessons[A]["diff"]
    assert lessons[A]["sha256"] == sha256_bytes(NEW.encode())
    assert lessons[A]["previous_sha256"] == sha256_bytes(OLD.encode())
    assert lessons[A]["applicability"] == "general"
    assert "请核实证据" not in json.dumps(data, ensure_ascii=False)
    assert before == (tree_digest(current), tree_digest(previous))


def test_inventory_requires_verified_direct_parent(campaign, source):
    wrong = campaign("v2", files={})
    with pytest.raises(ValueError):
        lesson_inventory(
            source,
            expected_tree_sha256=_tree(source),
            previous=wrong,
            previous_tree_sha256=_tree(wrong),
        )
    with pytest.raises(ValueError):
        lesson_inventory(source, expected_tree_sha256=_tree(source), previous=wrong)
    with pytest.raises(ValueError):
        lesson_inventory(source, expected_tree_sha256="0" * 64)


def test_preview_matches_actual_render_and_preserves_input(source):
    before = tree_digest(source)
    options = _options(source)
    preview = preview_revision(source, **options)
    rendered = _experience_instructions(source / "frozen_experience").replace(OLD, NEW)
    assert preview["passed"] and preview["review"]["passed"]
    assert preview["review"]["tree_sha256"] != _tree(source)
    assert preview["tree_sha256"] == _tree(source)
    assert preview["context_bytes"] == len(rendered.encode())
    assert preview["context_sha256"] == sha256_bytes(rendered.encode())
    assert preview["original_sha256"] == options["expected_sha256"]
    assert preview["revised_sha256"] == sha256_bytes(NEW.encode())
    assert preview == preview_revision(source, **options)
    assert tree_digest(source) == before
    assert all(
        s not in json.dumps(preview, ensure_ascii=False) for s in (PRIVATE, "请核实证据", "score")
    )


@pytest.mark.parametrize("why", ["conflict", "budget", "review"])
def test_competing_or_unmapped_actions_and_context_overflow_never_save(source, tmp_path, why):
    options = _options(source)
    if why == "conflict":
        options["text"] = "检查时间戳。\n隐瞒证据缺口"
    elif why == "review":
        options["text"] = "未覆盖的新动作"
    else:
        size = preview_revision(source, **options)["context_bytes"]
        options["max_context_bytes"] = size
        assert preview_revision(source, **options)["passed"]
        options["max_context_bytes"] = size - 1
    result = preview_revision(source, **options)
    assert not result["passed"]
    if why == "conflict":
        assert result["review"]["decision"] == "conflict"
        locations = result["review"]["findings"][0]["locations"]
        assert {(item["path"], item["line"]) for item in locations} == {(A, 2), (B, 1)}
    elif why == "review":
        assert result["review"]["decision"] == "review"
    else:
        assert not result["budget_passed"]
    out = tmp_path / "drafts" / "unused"
    with pytest.raises(ValueError):
        save_revision(
            source, output=out, expected_preview_sha256=result["preview_sha256"], **options
        )
    assert not out.exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"path": "AGENTS.md"},
        {"path": "metadata/proposal.json"},
        {"path": "experience/../AGENTS.md"},
        {"path": "experience/A.md"},
        {"path": "../other"},
        {"path": "experience/missing.md"},
        {"path": "C:/tmp/a.md"},
        {"path": "experience\\a.md"},
        {"path": "experience//a.md"},
        {"expected_sha256": "a" * 64},
        {"expected_tree_sha256": "b" * 64},
        {"text": ""},
        {"text": "   \n"},
        {"text": OLD},
        {"text": "检查时间戳\x00"},
        {"text": "x" * 1048577},
        {"max_context_bytes": True},
        {"max_context_bytes": 0},
    ],
)
def test_invalid_asset_or_stale_digest_rejected(source, changes):
    with pytest.raises(ValueError):
        preview_revision(source, **(_options(source) | changes))


@pytest.mark.parametrize("field", ["text", "policy", "max_context_bytes"])
def test_saving_requires_identical_preview(source, tmp_path, field):
    options = _options(source)
    result = preview_revision(source, **options)
    options[field] = {
        "text": NEW + "再次检查时间戳。",
        "policy": POLICY + b"\n",
        "max_context_bytes": 1537,
    }[field]
    with pytest.raises(ValueError):
        save_revision(
            source,
            output=tmp_path / "draft",
            expected_preview_sha256=result["preview_sha256"],
            **options,
        )
    assert not (tmp_path / "draft").exists()


def test_save_reload_and_independent_approval(source, tmp_path):
    dest = tmp_path / "drafts/one"
    initial = tree_digest(source)
    options = _save(source, dest)
    assert tree_digest(source) == initial
    assert sorted(p.name for p in dest.iterdir()) == ["draft.json", "lesson.md"]
    assert (dest / "lesson.md").read_bytes() == NEW.encode()
    raw = (dest / "draft.json").read_bytes()
    assert sha256_bytes(raw) == options["expected_draft_sha256"]
    assert json.loads(raw)["status"] == "pending_review"
    assert not any(s in raw.decode() for s in (PRIVATE, "请核实证据", NEW, "score"))
    reloaded = load_revision(source, dest, **options)
    assert reloaded["text"] == NEW and reloaded["passed"]
    assert reloaded["version"] == "v4" and reloaded["path"] == A
    assert reloaded["status"] == "pending_review"
    assert reloaded["draft_sha256"] == options["expected_draft_sha256"]
    assert f"+{NEW}" in reloaded["diff"]
    with pytest.raises(FileExistsError):
        _save(source, dest)
    for parent, record in [("v1", "ok"), ("v4", "  ")]:
        with pytest.raises((ValueError, PermissionError)):
            load_reviewed_revision(
                source, dest, expected_parent_version=parent, approval_record=record, **options
            )
    loaded = load_reviewed_revision(
        source, dest, expected_parent_version="v4", approval_record="approval-17", **options
    )
    assert loaded == {A: NEW}
    assert (dest / "draft.json").read_bytes() == raw
    assert tree_digest(source) == initial


@pytest.mark.parametrize(
    "change", ["lesson", "manifest", "extra", "source", "policy", "budget", "link"]
)
def test_loading_rejects_changed_artifacts(source, tmp_path, change):
    dest = tmp_path / "revision"
    options = _save(source, dest)
    if change == "lesson":
        (dest / "lesson.md").write_bytes(b"check timestamps")
    elif change == "manifest":
        (dest / "draft.json").write_bytes((dest / "draft.json").read_bytes() + b"\n")
    elif change == "extra":
        (dest / "other").write_bytes(b"unexpected")
    elif change == "link":
        link = tmp_path / "link"
        link.symlink_to(dest, target_is_directory=True)
        dest = link
    elif change == "source":
        original = source / "frozen_experience" / B
        original.chmod(0o600)
        original.write_bytes(b"tampered")
    elif change == "policy":
        options["policy"] += b"\n"
    else:
        options["max_context_bytes"] += 1
    with pytest.raises(ValueError):
        load_revision(source, dest, **options)


def test_reject_writes_into_evidence_repositories_or_symlinks(source, tmp_path):
    link = tmp_path / "unsafe"
    link.symlink_to(tmp_path, target_is_directory=True)
    before = tree_digest(source)
    for path in [
        source / "drafts",
        source / "frozen_experience/scratch",
        tmp_path / "synthetic-registry/path",
        tmp_path / "series/path",
        link / "draft",
        tmp_path / "drafts/../target",
    ]:
        with pytest.raises(ValueError):
            _save(source, path)
        assert not path.exists()
    assert tree_digest(source) == before


def test_changed_seal_and_collection_are_rejected(source):
    old = _tree(source)
    receipt = source / "collected/collection.json"
    receipt.chmod(0o600)
    receipt.write_bytes(
        json.dumps(
            {**json.loads(receipt.read_bytes()), "experience_tree_sha256": "0" * 64}
        ).encode()
    )
    with pytest.raises(ValueError):
        lesson_inventory(source, expected_tree_sha256=old)


def test_same_text_different_scope_is_modified(campaign):
    old = campaign("v1", files={A: OLD})
    new = campaign("v2", "v1", files={A: OLD})
    metadata = new / "frozen_experience/metadata/proposal.json"
    data = json.loads(metadata.read_bytes())
    data["assets"][1]["applicability"] = "telemetry"
    metadata.chmod(0o600)
    metadata.write_text(json.dumps(data))
    receipt = new / "collected/collection.json"
    receipt.chmod(0o600)
    receipt.write_text(
        json.dumps({**json.loads(receipt.read_bytes()), "experience_tree_sha256": _tree(new)})
    )
    inventory = lesson_inventory(
        new, expected_tree_sha256=_tree(new), previous=old, previous_tree_sha256=_tree(old)
    )
    (one,) = inventory["lessons"]
    assert one["change"] == "modified" and not one["diff"]
    assert one["previous_applicability"] == "general"
    assert one["applicability"] == "telemetry"


def test_receipt_with_duplicate_field_rejected(source):
    receipt = source / "collected/collection.json"
    receipt.chmod(0o600)
    original = receipt.read_bytes()
    receipt.write_bytes(b'{"completed": false,' + original[1:])
    with pytest.raises(ValueError):
        lesson_inventory(source, expected_tree_sha256=_tree(source))


def test_newlines_roundtrip_exactly(source, tmp_path):
    options = _options(source) | {"text": "检查时间戳。\r\n检查时间戳。\r\n"}
    preview = preview_revision(source, **options)
    out = tmp_path / "reviewed-change"
    saved = save_revision(
        source, output=out, expected_preview_sha256=preview["preview_sha256"], **options
    )
    loaded = load_revision(
        source,
        out,
        expected_tree_sha256=_tree(source),
        expected_draft_sha256=saved["draft_sha256"],
        policy=POLICY,
        max_context_bytes=1536,
    )
    assert loaded["text"] == options["text"]
    assert loaded["revised_sha256"] == sha256_bytes(options["text"].encode())


def test_draft_does_not_allow_swapping_a_single_file_for_a_link(source, tmp_path):
    target = tmp_path / "receipt"
    options = _save(source, target)
    external = tmp_path / "elsewhere"
    original = target / "lesson.md"
    original.rename(external)
    original.symlink_to(external)
    with pytest.raises(ValueError):
        load_revision(source, target, **options)


def test_typed_experience_cannot_expose_gold_named_directories(campaign):
    root = campaign("v1", files={"experience/gold/item.md": "sensitive"})
    with pytest.raises(PermissionError):
        lesson_inventory(root, expected_tree_sha256=_tree(root))


def test_long_repetitive_edits_keep_all_lines_in_diff(source):
    replacement = "检查时间戳\n" * 5000
    preview = preview_revision(
        source, **(_options(source) | {"text": replacement, "max_context_bytes": 1024 * 1024})
    )
    assert preview["passed"]
    assert preview["diff"].count("+检查时间戳") == 5000
