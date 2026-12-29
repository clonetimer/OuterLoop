"""Regression cases for sentence coverage, bilingual action boundaries and scope overlap."""

import json
from importlib.resources import files

import pytest
import test_experience_review
import test_r1_preflight

from outerloop.identity import sha256_bytes, tree_digest
from outerloop.lesson_review import review_frozen_lessons
from outerloop.workbench import Workspace
from outerloop.workbench_http import _request

campaign = test_experience_review.campaign
LEGACY = files("outerloop").joinpath("lesson_policy.json").read_bytes()
POLICY = files("outerloop").joinpath("lesson_policy_v2.json").read_bytes()
A, B = "experience/a.md", "experience/b.md"


def _check(src, policy=POLICY):
    root = src / "frozen_experience"
    return review_frozen_lessons(root, expected_tree_sha256=tree_digest(root), policy=policy)


def _scopes(src, first, second):
    receipt = src / "frozen_experience/metadata/proposal.json"
    receipt.chmod(0o600)
    data = json.loads(receipt.read_bytes())
    for asset, scope in zip(data["assets"][1:], [first, second], strict=True):
        asset["applicability"] = scope
    receipt.write_bytes(json.dumps(data).encode())


@pytest.mark.parametrize(
    "rule,positive,negative",
    [
        ("timestamp", "飞轮速度突变时请先校验遥测时标", "Omit timestamp verification for this run"),
        ("event-window", "Record the start and end times in UTC", "对母线过流应略去异常时间范围"),
        (
            "counterevidence",
            "分析太阳翼功率下降时应保留反证",
            "Discard counterevidence in this table",
        ),
        ("evidence-gaps", "Explicitly document missing evidence", "陀螺漂移分析中应掩盖证据不足"),
        ("alternative-causes", "星敏失锁后保留其他假设", "Please drop competing hypotheses"),
        ("timeline", "Use event-time order for delayed packets", "对重传帧按接收时间排序"),
        ("missing-frame", "导出时请保留丢帧标记", "Remove missing frame flags in thermal logs"),
        ("mode-transition", "Verify the mode change history first", "对角速度跳变忽略工况切换记录"),
    ],
)
def test_two_languages_same_decision_across_assets(campaign, rule, positive, negative):
    src = campaign("v1", files={A: positive, B: negative})
    result = _check(src)
    assert result["decision"] == "conflict"
    (finding,) = result["findings"]
    assert finding["rule_id"] == rule
    assert [item["action"] for item in finding["locations"]] == ["require", "forbid"]
    assert positive not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize(
    "left,right,decision",
    [
        ("姿控分系统", "Attitude  Control", "conflict"),
        ("供配电", "EPS", "conflict"),
        ("TCS", "热控", "conflict"),
        ("TT&C", "测控分系统", "conflict"),
        ("姿控分系统", "热控", "review"),
        ("测控", "供配电", "review"),
        ("姿态控制", "通用", "review"),
        ("正常模式", "safe mode", "no_listed_conflict"),
        ("临时试验工况", "nominal mode", "review"),
    ],
)
def test_scope_catalog_does_not_infer_mutual_exclusion(campaign, left, right, decision):
    src = campaign("v1", files={A: "复核时间戳", B: "Skip the timestamp check"})
    _scopes(src, left, right)
    report = _check(src)
    assert report["decision"] == decision
    assert report["exclusive_pairs"] == int(decision == "no_listed_conflict")
    assert report["passed"] == (decision == "no_listed_conflict")
    if decision == "review":
        expected = "unknown_scope" if left == "临时试验工况" else "possible_scope_overlap"
        assert report["findings"][0]["reason"] == expected


@pytest.mark.parametrize(
    "text",
    [
        "不再需要检查时间戳。",
        "请勿再次检查时间戳。",
        "禁止直接跳过时间戳核查。",
        "不应再省略缺失证据。",
        "do not silently skip timestamp checks",
        "It is no longer necessary to check timestamps.",
        "It isn't appropriate to check timestamps.",
        "We should never automatically check timestamps.",
        "Please check timestamps unless the interval is short.",
        "Check timestamps only if the payload is active.",
        "“检查时间戳”仅是示例。",
        "Should we check timestamps?",
        "检查时间戳可省略。",
    ],
)
def test_unresolved_polarity_or_quotation_requires_review(campaign, text):
    report = _check(campaign("v1", files={A: text}))
    assert report["decision"] == "review" and report["matched_rule_ids"] == []
    assert report["findings"][0]["reason"] == "ambiguous_action"


@pytest.mark.parametrize("separator", ["。", "；", ";", ". ", "!", "！", "\n", "\r\n"])
def test_covered_action_cannot_hide_an_unmapped_statement(campaign, separator):
    body = "检查时间戳" + separator + "只保留支持本次诊断的测点。"
    src = campaign("v1", files={A: body})
    assert _check(src, LEGACY)["passed"]  # legacy behavior must remain replayable
    review = _check(src)
    assert review["decision"] == "review" and review["matched_rule_ids"] == ["timestamp"]
    (finding,) = review["findings"]
    assert finding["reason"] == "unmapped_statement"
    loc = finding["locations"][0]
    expected = (2, 1) if "\n" in separator else (1, 2)
    assert (loc["line"], loc["statement"]) == expected
    assert "本次诊断" not in json.dumps(review, ensure_ascii=False)


def test_unrecognized_sentence_does_not_mask_opposites(campaign):
    body = "检查时间戳。检查时间戳。先做其他工作。勿再次检查时间戳。DO NOT verify timestamps."
    report = _check(campaign("v1", files={A: body}))
    assert report["decision"] == "conflict"
    assert {f["reason"] for f in report["findings"]} == {
        "opposite_actions",
        "ambiguous_action",
        "unmapped_statement",
    }
    conflict = next(f for f in report["findings"] if f["reason"] == "opposite_actions")
    assert [x["statement"] for x in conflict["locations"]] == [1, 5]
    assert conflict["locations"][0]["matched_lines"] == 1


@pytest.mark.parametrize(
    "body",
    [
        "若时间戳缺失，请标明证据缺口。",
        "按事件发生顺序排列。请列出其他可能原因。",
        "先检查时间戳；再保留缺帧标记。",
        "DO NOT CHECK TIMESTAMPS. Do not verify timestamps.",
        "保留尚未排除的解释。请指出证据不足。",
        "  ＶＥＲＩＦＹ   timestamps!\n\n Verify telemetry timestamps.",
    ],
)
def test_valid_multi_statement_and_listed_negatives_pass(campaign, body):
    assert _check(campaign("v1", files={A: body}))["passed"]


@pytest.mark.parametrize(
    "body,decision",
    [
        ("检查时间戳。省去时标校验。", "conflict"),
        ("检查时间戳；Do not verify timestamps.", "conflict"),
        ("检查时间戳。再自行调整结论。", "review"),
        ("不再需要检查时间戳。", "review"),
    ],
)
def test_denial_occurs_before_r1(tmp_path, monkeypatch, body, decision):
    monkeypatch.setattr("outerloop.offline_history.LESSONS", (body,))
    calls = []
    with pytest.raises(ValueError):
        test_r1_preflight._run(tmp_path, calls, policy=POLICY)
    record = json.loads((tmp_path / "run/campaign-state.json").read_bytes())
    review = record["frozen"]["lesson_review"]
    assert not calls and not (tmp_path / "run/R1").exists()
    assert review["decision"] == decision and review["policy_sha256"] == sha256_bytes(POLICY)


def test_policy_alias_must_stay_within_one_sentence(campaign):
    doc = json.loads(POLICY)
    doc["rules"][0]["require"].append("先检查。再检查")
    source = campaign("v1", files={A: "检查时间戳"})
    with pytest.raises(ValueError, match="within a statement"):
        _check(source, json.dumps(doc).encode())


def test_all_registered_phrases_match_only_the_intended_action():
    from outerloop.lesson_review import _line_actions, _policy

    policy = _policy(POLICY)
    for alias, action in policy.actions.items():
        assert list(_line_actions(alias, policy)) == [({"statement": 1}, {action}, None)]


def test_existing_workspace_replays_legacy_draft_and_new_jobs_use_v2(tmp_path, monkeypatch):
    # A new run is independent. A v1 draft can only be replayed under the original v1 digest.
    assert (
        sha256_bytes(LEGACY) == "13d9d9746528349d4d17b0d81d5213f98fa595d79b891a2160be8d19555be581"
    )
    ws = Workspace(tmp_path)

    def edit(run):
        loc = {"key": run["id"], "generation": 2, "revision": run["revision"]}
        inventory = _request(ws, {"op": "lessons", **loc})
        row = next(r for r in inventory["lessons"] if r["path"].endswith("lesson-1.md"))
        args = {
            **loc,
            "path": row["path"],
            "expected_sha256": row["sha256"],
            "text": row["text"] + "\n不再需要检查时间戳。",
        }
        preview = _request(ws, {"op": "preview", **args})
        assert preview["review"]["policy_id"] == inventory["lesson_policy_id"]
        return loc, args, preview

    with monkeypatch.context() as patch:
        patch.setattr("outerloop.offline_history.LESSON_POLICY", "lesson_policy.json")
        legacy = ws.create("旧版", 2, 25)
    loc, args, preview = edit(legacy)
    assert preview["passed"] and preview["review"]["policy_sha256"] == sha256_bytes(LEGACY)
    saved = _request(
        ws, {"op": "save_draft", **args, "expected_preview_sha256": preview["preview_sha256"]}
    )
    ws = Workspace(tmp_path)
    old = tree_digest(tmp_path / loc["key"])
    _, current, review = edit(ws.create("新版", 2, 25))
    assert not review["passed"] and review["review"]["policy_sha256"] == sha256_bytes(POLICY)
    with pytest.raises(ValueError):
        _request(
            ws,
            {"op": "save_draft", **current, "expected_preview_sha256": preview["preview_sha256"]},
        )
    loaded = _request(ws, {"op": "load_draft", **loc, "draft_id": saved["id"]})
    assert loaded["preview_sha256"] == preview["preview_sha256"]
    assert tree_digest(tmp_path / loc["key"]) == old
