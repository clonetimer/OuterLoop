"""Offline reports use verified series and separate registry snapshots."""

from copy import deepcopy
from html.parser import HTMLParser

import pytest

from outerloop.evaluation_report import render_evaluation_report
from outerloop.workbench import Workspace
from outerloop.workbench_review import comparative


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory):
    root = tmp_path_factory.mktemp("review")
    ws = Workspace(root / "private-directory")
    pending = ws.create("审阅演练", 4, 25)
    final = ws.create("回归复核", 6, 25)
    approved = ws.decide(
        pending["id"], pending["revision"], "approve", "v4", "private review words"
    )
    back = ws.decide(
        pending["id"], approved["revision"], "rollback", "v2", "private rollback words"
    )
    compare = comparative(
        ws, key=final["id"], reference=pending["id"], generation=6, reference_generation=4
    )
    old = ws.root / final["id"] / "series"
    (old / "series-state.json").unlink()
    readonly = Workspace(root / "external", [old])
    attached = readonly.view(readonly.list()[0]["id"])
    return pending, approved, back, final, compare, attached


def test_rejection_explains_reference_scores_and_preserves_evidence(snapshots):
    *_, final, comparison, _ = snapshots
    original = deepcopy((final, comparison))
    html = render_evaluation_report(final, comparison)
    assert "末代原始判定" in html and "已拦截" in html
    assert "关键任务退化" in html and "飞轮力矩衰减" in html and "载荷温度偏差" in html
    assert "0.920" in html and "0.720" in html and "−0.200" in html
    assert "跨实验对比" in html and "+0.069" in html and "−0.120" in html
    assert "合成" in html and "独立重复" in html
    assert "证据索引" in html
    last = final["trend"]["generations"][-1]
    for field in ("state_sha256", "tree_sha256", "context_sha256", "evidence_tree_sha256"):
        assert last[field] in html
    assert comparison["left"]["state_sha256"] in html
    assert original == (final, comparison)
    assert html == render_evaluation_report(final, comparison)


def test_manual_activation_and_rollback_do_not_rewrite_original(snapshots):
    pending, approved, back, *_ = snapshots
    for source, expected in [
        (pending, "等待审核"),
        (approved, "已手动激活"),
        (back, "已回滚"),
    ]:
        html = render_evaluation_report(source)
        assert expected in html and "待人工审批" in html
        assert f"当前生效 {source['active']}" in html
        assert source["revision"] in html and source["trend"]["series"]["state_sha256"] in html
        assert "private" not in html and "跨实验对比" not in html


def test_readonly_legacy_has_no_inferred_registry_approval_or_token_count(snapshots):
    old = deepcopy(snapshots[-1])
    old["trend"]["provenance"]["model_spec"] = "/private-directory/secret/model"
    old["name"] = "private-directory / client"
    html = render_evaluation_report(old)
    assert "只读" in html and "未记录" in html
    assert "未接入" in html and "当前生效 v" not in html
    assert "private-directory" not in html and "Token 用量未记录" in html
    assert "已拦截" not in html and "待人工审批" not in html


def test_rejects_wrong_reference_or_subject(snapshots):
    pending, _, _, final, comparison, _ = snapshots
    with pytest.raises(ValueError):
        render_evaluation_report(pending, comparison)
    with pytest.raises(ValueError):
        render_evaluation_report(final, comparison | {"direction": "left-right"})
    with pytest.raises(ValueError):
        render_evaluation_report(final, comparison | {"independent_replicates": True})


class _PassiveHTML(HTMLParser):
    def handle_starttag(self, tag, attrs):
        assert tag not in {"script", "link", "iframe", "object", "img", "form", "embed"}
        assert not any(a.startswith("on") or a in {"href", "src", "action"} for a, _ in attrs)


def test_passive_printable_html_does_not_serialize_freeform_metadata(snapshots):
    final, comparison = deepcopy(snapshots[3:5])
    final["name"] = '<img src="example" onerror="alert(1)">'
    final["history"][0]["approval"] = "private note"
    final["trend"]["provenance"]["api_key"] = "private secret"
    last = final["trend"]["generations"][-1]
    last["r0_session_id"] = "/private/folder"
    last["items"][0]["item_id"] = "sk-proj-private-abcdef123456"
    comparison["left_name"] = "private attachment"
    html = render_evaluation_report(final, comparison)
    assert "private" not in html
    assert "default-src 'none'" in html and "@media print" in html
    _PassiveHTML().feed(html)


def test_cross_section_can_use_an_earlier_generation_without_switching_verdict(snapshots):
    from outerloop.experiment_compare import compare_experiments

    pending, _, _, final, *_ = snapshots
    comparison = compare_experiments(pending["trend"], final["trend"], left_index=2, right_index=3)
    html = render_evaluation_report(final, comparison)
    assert "本实验第 3 代" in html and "参照实验第 2 代" in html
    assert "v6 已拦截" in html and "当前生效 v5" in html
    assert comparison["right"]["state_sha256"] in html
    assert comparison["left"]["state_sha256"] in html


def test_rollback_history_does_not_hide_initial_activation(snapshots):
    back = snapshots[2]
    html = render_evaluation_report(back)
    assert "激活 v4 → 回滚至 v2" in html
    assert "可回滚至 v1" in html
    assert "v4 待人工审批" in html
    assert "v4 等待审核" not in html
