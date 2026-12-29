"""The browser selects experiments, never their results or a completed exercise."""

import json
import shutil

import pytest

from outerloop.workbench import Workspace
from outerloop.workbench_http import _request


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    ws = Workspace(tmp_path_factory.mktemp("scenarios"))
    a, b = (ws.create(f"实验 {n}", n, 25)["id"] for n in (4, 6))
    return ws.root, a, b


@pytest.fixture
def lab(runs, tmp_path):
    root, a, b = runs
    return Workspace(shutil.copytree(root, tmp_path / "lab")), a, b


def call(ws, op, **args):
    return _request(ws, {"op": op, **args})


def test_guided_flow_replays_manual_actions_and_saved_changes(lab):
    ws, a, b = lab
    start = call(ws, "exercise", base=a, trial=None)
    assert start["next"] == "approve"
    assert start["draft_sha256"] is None and start["comparison"] is None
    assert not start["approved"] and not start["rolled_back"]
    base = call(ws, "view", key=a)
    ok = call(
        ws,
        "decide",
        key=a,
        revision=base["revision"],
        action="approve",
        version="v4",
        note="审批文字不能导出",
    )
    assert call(ws, "exercise", base=a, trial=None)["next"] == "rollback"
    back = call(
        ws,
        "decide",
        key=a,
        revision=ok["revision"],
        action="rollback",
        version="v2",
        note="演练恢复",
    )
    assert call(ws, "exercise", base=a, trial=b)["next"] == "draft"
    args = {"key": a, "generation": 4, "revision": back["revision"]}
    row = next(
        r for r in call(ws, "lessons", **args)["lessons"] if r["path"].endswith("lesson-1.md")
    )
    edit = dict(
        **args,
        path=row["path"],
        expected_sha256=row["sha256"],
        text=row["text"] + "\n若时间戳缺失，请标明证据缺口。",
    )
    preview = call(ws, "preview", **edit)
    saved = call(ws, "save_draft", **edit, expected_preview_sha256=preview["preview_sha256"])
    assert call(ws, "exercise", base=a, trial=None)["next"] == "trial"
    record = call(Workspace(ws.root), "exercise", base=a, trial=b)
    assert record["next"] == "compare" and record["approved"] and record["rolled_back"]
    assert record["base"]["active"] == "v2" and record["trial"]["active"] == "v5"
    assert record["draft_sha256"] == saved["draft_sha256"]
    assert record["comparison"]["regressed"] == 2
    assert record["comparison"]["critical_regressions"] == 1
    assert record["blocked"] and record["synthetic"] and not record["real_model_verified"]
    serialized = json.dumps(record, ensure_ascii=False)
    for private in ("审批文字不能导出", "时间戳缺失", str(ws.root)):
        assert private not in serialized
    (ws.root / a / "revisions" / saved["id"] / "lesson.md").write_text("edited")
    with pytest.raises(ValueError):
        call(ws, "exercise", base=a, trial=b)


def test_rollback_without_review_is_never_counted_as_approval(lab):
    ws, a, b = lab
    ws.decide(a, ws.view(a)["revision"], "rollback", "v2", "not approved")
    progress = call(ws, "exercise", base=a, trial=b)
    assert progress["next"] == "restart" and not progress["approved"]
    assert not progress["rolled_back"]


def test_guide_rejects_wrong_sessions_and_forged_results(lab, tmp_path):
    ws, a, b = lab
    for request in (
        {"base": b, "trial": a},
        {"base": a, "trial": a},
        {"base": a, "trial": b, "approved": True},
        {"base": "../", "trial": None},
    ):
        with pytest.raises(ValueError):
            call(ws, "exercise", **request)
    other = Workspace(tmp_path / "ro", [ws.root / a / "series"])
    with pytest.raises(ValueError):
        call(other, "exercise", base=other.list()[0]["id"], trial=None)


def test_evaluation_pins_displayed_view_and_rebuilds_comparison(lab):
    ws, a, b = lab
    data = call(ws, "view", key=b)
    selected = {"reference": a, "generation": 6, "reference_generation": 4}
    comparison = call(ws, "compare", key=b, **selected)
    pair = dict(
        **selected,
        left_sha256=comparison["left"]["state_sha256"],
        right_sha256=comparison["right"]["state_sha256"],
    )
    args = {"key": b, "view_sha256": data["view_sha256"]}
    body = call(ws, "evaluation", **args, pair=pair)["html"]
    assert "综合评估报告" in body and "跨实验对比" in body
    assert "飞轮力矩衰减" in body and str(ws.root) not in body
    for field, bad in (
        ("generation", 5),
        ("left_sha256", "1" * 64),
        ("reference", b),
        ("right_sha256", None),
        ("items", []),
    ):
        with pytest.raises(ValueError):
            call(ws, "evaluation", **args, pair={**pair, field: bad})
    for invalid in (False, [], "report", comparison, {}):
        with pytest.raises(ValueError):
            call(ws, "evaluation", **args, pair=invalid)
    approval = call(ws, "view", key=a)
    fresh = call(
        ws,
        "decide",
        key=a,
        revision=approval["revision"],
        action="approve",
        version="v4",
        note="仅保存在本地意见",
    )
    with pytest.raises(ValueError, match="版本已变化"):
        call(ws, "evaluation", key=a, view_sha256=approval["view_sha256"], pair=None)
    result = call(ws, "evaluation", key=a, view_sha256=fresh["view_sha256"], pair=None)
    assert "综合评估报告" in result["html"] and "仅保存在本地意见" not in result["html"]


def test_external_report_validates_the_snapshot(lab, tmp_path):
    ws, _a, b = lab
    other = Workspace(tmp_path / "viewer", [ws.root / b / "series"])
    key = other.list()[0]["id"]
    view = call(other, "view", key=key)
    assert view["revision"] is None and view["view_sha256"]
    body = call(other, "evaluation", key=key, view_sha256=view["view_sha256"], pair=None)["html"]
    assert "只读" in body
    with pytest.raises(ValueError):
        call(other, "evaluation", key=key, view_sha256=None, pair=None)
