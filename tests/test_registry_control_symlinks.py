import hashlib

import pytest

from outerloop.content import AssetKind, ContentAsset
from outerloop.registry import ContentRegistry


def _register_candidate(tmp_path):
    source = tmp_path / "candidate"
    source.mkdir()
    text = "Use frozen evidence and preserve the evaluator."
    (source / "AGENTS.md").write_text(text, encoding="utf-8")
    asset = ContentAsset(
        asset_id="root-instructions",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version="1.0.0",
        source="test",
        applicability="all tasks",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
    )
    registry = ContentRegistry(tmp_path / "registry")
    registry.register(source, version="1.0.0", assets=(asset,))
    return registry


def test_registry_rejects_symlinked_control_files_on_open(tmp_path):
    root = tmp_path / "registry"
    root.mkdir()
    external = tmp_path / "external.jsonl"
    external.write_text("untouched", encoding="utf-8")
    (root / "activation-history.jsonl").symlink_to(external)
    with pytest.raises(ValueError, match="cannot be symlinks"):
        ContentRegistry(root)
    assert external.read_text(encoding="utf-8") == "untouched"


def test_registry_rejects_history_symlink_before_activation(tmp_path):
    registry = _register_candidate(tmp_path)
    external = tmp_path / "external.jsonl"
    external.write_text("untouched", encoding="utf-8")
    registry.history_file.symlink_to(external)
    with pytest.raises(ValueError, match="cannot be symlinks"):
        registry.activate("1.0.0", approval="review-123", gate_passed=True)
    assert external.read_text(encoding="utf-8") == "untouched"
    assert not registry.active_file.exists()


def test_registry_rejects_active_pointer_symlink(tmp_path):
    root = tmp_path / "registry"
    root.mkdir()
    external = tmp_path / "active.json"
    external.write_text('{"version":"1.0.0"}', encoding="utf-8")
    (root / "active.json").symlink_to(external)
    with pytest.raises(ValueError, match="cannot be symlinks"):
        ContentRegistry(root)


def test_register_readonly_package_cleans_failed_staging_and_preserves_source(tmp_path):
    from dataclasses import replace

    from outerloop.experience import freeze_experience
    from outerloop.identity import tree_digest

    source = tmp_path / "source"
    (source / "skills/example").mkdir(parents=True)
    (source / "skills/example/SKILL.md").write_text("frozen text")
    (source / "AGENTS.md").write_text("required")
    frozen = tmp_path / "frozen"
    digest = freeze_experience(source, frozen)["tree_sha256"]
    registry = ContentRegistry(tmp_path / "registry")
    asset = ContentAsset(
        asset_id="root",
        kind=AssetKind.INSTRUCTIONS,
        path="AGENTS.md",
        version="v1",
        source="test",
        applicability="all",
        sha256="0" * 64,
    )
    with pytest.raises(ValueError, match="hash mismatch"):
        registry.register(frozen, version="v1", assets=(asset,))
    assert not list(registry.versions.iterdir())
    correct = replace(asset, sha256=hashlib.sha256(b"required").hexdigest())
    target = registry.register(frozen, version="v1", assets=(correct,))
    assert (target / "content-manifest.json").is_file()
    assert tree_digest(frozen) == digest
    assert all(not (p.stat().st_mode & 0o222) for p in (frozen, target, target / "skills/example"))
    assert not (frozen / "content-manifest.json").exists()


@pytest.mark.parametrize("failure", ["open", "sync", "partial", "replace"])
def test_failure_preserves_last_activation(tmp_path, monkeypatch, failure):
    import os

    registry = _register_candidate(tmp_path)
    registry.activate("1.0.0", approval="initial", gate_passed=True)
    initial = registry.active_file.read_bytes(), registry.history_file.read_bytes()
    source = tmp_path / "candidate"
    asset = ContentAsset(
        "next",
        AssetKind.INSTRUCTIONS,
        "AGENTS.md",
        "2.0.0",
        "test",
        "general",
        hashlib.sha256((source / "AGENTS.md").read_bytes()).hexdigest(),
    )
    registry.register(source, version="2.0.0", assets=(asset,))
    real_open = os.open

    def fail(*args, **kwargs):
        raise PermissionError("injected IO failure")

    def open_except_history(path, *args, **kwargs):
        if path == registry.history_file:
            fail()
        return real_open(path, *args, **kwargs)

    real_write, real_sync = os.write, os.fsync
    count = 0

    def fail_history_sync(fd):
        nonlocal count
        count += 1
        if count == 2:
            fail()
        real_sync(fd)

    if failure == "open":
        monkeypatch.setattr(os, "open", open_except_history)
    elif failure == "sync":
        monkeypatch.setattr(os, "fsync", fail_history_sync)
    elif failure == "partial":
        monkeypatch.setattr(os, "write", lambda fd, data: real_write(fd, data[:3]))
    else:
        monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="injected IO|incomplete activation"):
        registry.activate("2.0.0", approval="new", gate_passed=True)
    assert (registry.active_file.read_bytes(), registry.history_file.read_bytes()) == initial


def test_active_content_rejects_empty_manifest(tmp_path):
    import json

    registry = _register_candidate(tmp_path)
    registry.activate("1.0.0", approval="initial", gate_passed=True)
    path = registry.versions / "1.0.0/content-manifest.json"
    path.chmod(0o600)
    path.write_text(json.dumps(json.loads(path.read_bytes()) | {"assets": []}))
    with pytest.raises(ValueError):
        registry.active_content()


def test_proposal_cannot_omit_rendered_files_or_relabel_scope(tmp_path):
    import json

    from test_series import _campaign_package

    registry = ContentRegistry(tmp_path / "registry")
    _campaign_package(tmp_path / "generation", "v1", None)
    source = tmp_path / "generation/frozen_experience"
    extra = source / "experience/extra.md"
    extra.parent.mkdir()
    extra.write_text("unlisted")
    with pytest.raises(ValueError):
        registry.register_proposal(source)
    extra.unlink()
    dest = registry.register_proposal(source)
    path = dest / "content-manifest.json"
    path.chmod(0o600)
    manifest = json.loads(path.read_bytes())
    manifest["assets"][0]["applicability"] = "changed"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        registry.activate("v1", approval="review", gate_passed=True)


def test_existing_activation_lock_prevents_parallel_update(tmp_path):
    registry = _register_candidate(tmp_path)
    lock = registry.root / ".activation.lock"
    lock.mkdir()
    with pytest.raises(FileExistsError):
        registry.activate("1.0.0", approval="concurrent", gate_passed=True)
    assert lock.is_dir() and registry.active_version is None
    assert not registry.history_file.exists()
    assert not list(registry.root.glob("active-*.json"))
