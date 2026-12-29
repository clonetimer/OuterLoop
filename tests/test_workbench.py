"""Exercise changes to the synthetic registry without touching production data."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from outerloop.identity import tree_digest
from outerloop.workbench import Workspace


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    ws = Workspace(tmp_path_factory.mktemp("source"))
    run = ws.create("待审实验", 3, 20)
    return ws.root / run["id"]


@pytest.fixture
def saved(tmp_path, example):
    import shutil

    ws = Workspace(tmp_path / "实验 记录")
    shutil.copytree(example, ws.root / example.name)
    return ws, example.name


def test_registry_transitions_are_separate_from_the_frozen_series(saved):
    ws, key = saved
    source = ws.root / key / "series"
    digest = tree_digest(source)
    r = ws.view(key)
    assert r["active"] == "v2" and r["pending"] == "v3" and r["rollback"] == ["v1"]
    assert r["trend"]["generations"][-1]["decision"]["status"] == "awaiting_human_approval"
    assert ws.list()[0]["name"] == "待审实验"
    with pytest.raises(ValueError):
        ws.decide(key, r["revision"], "approve", "v3", "  ")
    with pytest.raises(ValueError):
        ws.decide(key, r["revision"], "approve", "v1", "wrong version")
    signed = ws.decide(key, r["revision"], "approve", "v3", "演示复核")
    assert signed["pending"] is None and signed["active"] == "v3"
    assert signed["rollback"] == ["v2", "v1"]
    assert "演示复核" not in json.dumps(signed, ensure_ascii=False)
    with pytest.raises(ValueError, match="刷新"):
        ws.decide(key, r["revision"], "rollback", "v2", "stale view")
    rolled = ws.decide(key, signed["revision"], "rollback", "v1", "回退测试")
    assert rolled["active"] == "v1" and rolled["rollback"] == []
    assert rolled["history"][-1]["action"] == "rollback"
    with pytest.raises(ValueError):
        ws.decide(key, rolled["revision"], "approve", "v3", "wrong parent")
    assert tree_digest(source) == digest
    assert Workspace(ws.root).view(key)["active"] == "v1"


def test_blocked_generation_cannot_be_approved_or_rolled_to(tmp_path):
    ws = Workspace(tmp_path / "runs")
    r = ws.create("历史保护", 6, 100)
    assert r["active"] == "v5" and r["pending"] is None
    assert r["trend"]["generations"][-1]["decision"]["historical_reasons"]
    for action in ("approve", "rollback"):
        with pytest.raises(ValueError):
            ws.decide(r["id"], r["revision"], action, "v6", "must not work")
    assert ws.view(r["id"])["active"] == "v5"


def test_external_series_is_read_only(tmp_path, example):
    root = example / "series"
    digest = tree_digest(example)
    ws = Workspace(tmp_path / "other", [root])
    key = ws.list()[0]["id"]
    r = ws.view(key)
    assert r["readonly"] and not r["pending"] and not r["rollback"]
    with pytest.raises(ValueError):
        ws.decide(key, r["revision"], "approve", "v3", "forbidden")
    assert tree_digest(example) == digest


@pytest.mark.parametrize(
    "target",
    [
        "synthetic-registry/active.json",
        "synthetic-registry/activation-history.jsonl",
        "series/series-state.json",
        "synthetic-registry/versions/v3/AGENTS.md",
    ],
)
def test_changes_to_a_run_block_writes_and_do_not_break_listing(saved, target):
    ws, key = saved
    r = ws.view(key)
    file = ws.root / key / target
    file.chmod(0o600)
    file.write_bytes(b"{}\n")
    with pytest.raises(ValueError):
        ws.decide(key, r["revision"], "approve", "v3", "stale")
    assert ws.list()[0]["invalid"]


@pytest.mark.parametrize(
    "name,n,limit",
    [
        ("  ", 2, 25),
        ("x", 1, 0),
        ("a", 7, 0),
        ("b", 5, 101),
        ("b", 3, True),
    ],
)
def test_invalid_requests_do_not_start_a_run(tmp_path, name, n, limit):
    ws = Workspace(tmp_path)
    with pytest.raises(ValueError):
        ws.create(name, n, limit)
    with pytest.raises(ValueError):
        ws.view("../secrets")
    assert not list(tmp_path.iterdir())


def test_core_import_without_unix_relay(tmp_path):
    script = """
import socketserver
if hasattr(socketserver, 'UnixStreamServer'):
    del socketserver.UnixStreamServer
from outerloop import UnixModelRelay
try:
    UnixModelRelay('endpoint.sock', None)
except RuntimeError as exc:
    assert 'Unix' in str(exc)
else:
    raise AssertionError('missing Unix relay must fail closed')
"""
    subprocess.run([sys.executable, "-c", script], check=True, cwd=Path(__file__).parents[1])
