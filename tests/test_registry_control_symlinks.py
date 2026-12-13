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
