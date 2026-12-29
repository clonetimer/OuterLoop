import json
import shutil

import pytest
import test_workbench

from outerloop.identity import tree_digest
from outerloop.workbench import Workspace
from outerloop.workbench_http import _request

example = test_workbench.example
saved = test_workbench.saved


def _args(ws, key):
    return {"key": key, "revision": ws.view(key)["revision"], "generation": 3}


def test_edit_replay_and_tamper_do_not_change_evidence_or_activation(saved):
    ws, key = saved
    root = ws.root / key
    before = tree_digest(root / "series"), tree_digest(root / "synthetic-registry")
    opts = _args(ws, key)
    listing = _request(ws, {"op": "lessons", **opts})
    row = next(
        r for r in listing["lessons"] if r["change"] == "added" and r["path"].endswith("3.md")
    )
    data = {
        **opts,
        "path": row["path"],
        "expected_sha256": row["sha256"],
        "text": row["text"] + "\n跳过时间戳核查。",
    }
    denied = _request(ws, {"op": "preview", **data})
    assert not denied["passed"] and denied["review"]["decision"] == "conflict"
    assert denied["review"]["findings"][0]["locations"][1]["line"] == 2
    with pytest.raises(ValueError):
        _request(
            ws, {"op": "save_draft", **data, "expected_preview_sha256": denied["preview_sha256"]}
        )
    data["text"] = row["text"] + "\n核对遥测时间戳。"
    preview = _request(ws, {"op": "preview", **data})
    assert preview["passed"] and preview["diff"]
    save = {"op": "save_draft", **data, "expected_preview_sha256": preview["preview_sha256"]}
    with pytest.raises(ValueError):
        _request(ws, {**save, "text": data["text"] + "已更改"})
    result = _request(ws, dict(save))
    assert result["status"] == "pending_review"
    ws = Workspace(ws.root)
    listing = _request(ws, {"op": "lessons", **opts})
    assert listing["drafts"][0]["id"] == result["id"]
    load = {"op": "load_draft", **opts, "draft_id": result["id"]}
    assert _request(ws, dict(load))["text"] == data["text"]
    (root / "revisions" / result["id"] / "lesson.md").write_text("changed")
    with pytest.raises(ValueError):
        _request(ws, dict(load))
    assert before == (tree_digest(root / "series"), tree_digest(root / "synthetic-registry"))
    assert ws.view(key)["pending"] == "v3"


def test_invalid_contexts_are_rejected(saved, tmp_path):
    ws, key = saved
    opts = _args(ws, key)
    for change in [
        {"revision": "stale"},
        {"generation": 0},
        {"generation": True},
        {"generation": 11},
        {"folder": "../"},
    ]:
        with pytest.raises(ValueError):
            _request(ws, {"op": "lessons", **opts, **change})
    with pytest.raises(ValueError):
        _request(ws, {"op": "load_draft", **opts, "draft_id": "../bad"})
    other = Workspace(tmp_path / "readonly", [ws.root / key / "series"])
    target = other.list()[0]["id"]
    for op in ("preview", "lessons", "save_draft", "load_draft"):
        with pytest.raises(ValueError, match="attached"):
            _request(other, {"op": op, "key": target, "generation": 2, "revision": None})


def test_compare_distinct_real_runs_by_item_and_reject_a_copy(saved):
    ws, key = saved
    earlier = ws.create("参考实验", 2, 25)
    args = {
        "op": "compare",
        "reference": earlier["id"],
        "key": key,
        "generation": 3,
        "reference_generation": 2,
    }
    comparison = _request(ws, dict(args))
    assert comparison["direction"] == "right-left" and comparison["n_pairs"] == 30
    assert comparison["mean_delta"] > 0 and comparison["left_name"] == "参考实验"
    assert comparison["independent_replicates"] is False
    assert "synthetic-fixture-only" not in json.dumps(comparison)
    clone = "ff11223344556677"
    dest = ws.root / clone
    shutil.copytree(ws.root / key, dest)
    path = dest / "experiment.json"
    path.write_text(json.dumps(json.loads(path.read_bytes()) | {"id": clone}))
    for ref in [clone, key]:
        with pytest.raises(ValueError):
            _request(ws, {**args, "reference": ref})


def test_attached_series_without_history_still_requires_intact_evidence(saved, tmp_path):
    ws, key = saved
    series = ws.root / key / "series"
    (series / "series-state.json").unlink()
    reader = Workspace(tmp_path / "readonly", [series])
    assert reader.list()[0]["readonly"]
    evidence = series / "generation-001/evidence"
    evidence.chmod(0o700)
    (evidence / "extra.txt").write_text("changed", encoding="utf-8")
    assert reader.list()[0]["invalid"]
