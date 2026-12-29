import argparse
import json
from pathlib import Path

import pytest
import test_experience_review

from outerloop.identity import sha256_bytes, tree_digest
from outerloop.lesson_review import (
    add_lesson_parser,
    review_frozen_lessons,
    review_lessons,
    run_lesson_review,
)

campaign = test_experience_review.campaign
POLICY = Path(__file__).resolve().parents[1] / "outerloop" / "lesson_policy.json"


def review(path, policy=None, **kwargs):
    root = path / "frozen_experience"
    return review_frozen_lessons(
        root,
        expected_tree_sha256=kwargs.get("digest", tree_digest(root)),
        policy=POLICY.read_bytes() if policy is None else policy,
    )


def edit(path, mutate):
    root = path / "frozen_experience"
    file = root / "metadata/proposal.json"
    file.chmod(0o600)
    receipt = json.loads(file.read_bytes())
    mutate(receipt)
    file.write_text(json.dumps(receipt))
    return root


def test_same_file_and_nested_negative_alias_with_evidence_locations(campaign):
    src = campaign(
        "v1", files={"experience/a.md": "private\n检查时间戳\nDO NOT check  timestamps."}
    )
    before = tree_digest(src)
    report = review(src)
    assert report == review(src)
    assert report["decision"] == "conflict" and report["passed"] is False
    assert report["policy_sha256"] == sha256_bytes(POLICY.read_bytes())
    assert report["tree_sha256"] == tree_digest(src / "frozen_experience")
    (finding,) = report["findings"]
    assert finding["reason"] == "opposite_actions" and finding["rule_id"] == "timestamp"
    assert [item["line"] for item in finding["locations"]] == [2, 3]
    assert all(item["path"] == "experience/a.md" for item in finding["locations"])
    assert all(item["scope"] == "general" for item in finding["locations"])
    rendered = json.dumps(report, ensure_ascii=False)
    assert not any(word in rendered for word in ["private", "检查时间戳", "check", "score", "R1"])
    assert tree_digest(src) == before


def test_cross_asset_duplicates_are_grouped_and_scope_synonyms_match(campaign):
    src = campaign(
        "v1",
        files={
            "experience/a.md": "核对遥测时间戳\n检查时间戳",
            "experience/b.md": "skip timestamp checks",
            "experience/c.md": "check timestamps",
        },
    )
    edit(src, lambda p: p["assets"][2].update(applicability="通用"))
    report = review(src)
    (finding,) = report["findings"]
    assert [l["path"] for l in finding["locations"]] == ["experience/a.md", "experience/b.md"]
    assert finding["locations"][0]["matched_lines"] == 3
    assert not report["passed"]


@pytest.mark.parametrize(
    "scope,decision,reason",
    [
        ("SAFE  MODE", "no_listed_conflict", None),
        ("正常模式", "conflict", "opposite_actions"),
        ("general", "review", "possible_scope_overlap"),
        ("special-mode", "review", "unknown_scope"),
    ],
)
def test_scope_boundaries(campaign, scope, decision, reason):
    src = campaign(
        "v1",
        files={
            "experience/a.md": "verify telemetry timestamps",
            "experience/b.md": "禁止核对遥测时间戳",
        },
    )

    def scopes(p):
        p["assets"][1]["applicability"] = "nominal mode"
        p["assets"][2]["applicability"] = scope

    edit(src, scopes)
    report = review(src)
    assert report["decision"] == decision
    assert report["passed"] == (reason is None)
    assert [f["reason"] for f in report["findings"]] == ([] if not reason else [reason])
    if reason is None:
        assert report["exclusive_pairs"] == 1


@pytest.mark.parametrize(
    "body",
    [
        "",
        "recheck timestamps",
        "check timestampsXYZ",
        "only unrelated words",
        "未检查时间戳",
        "do not skip timestamp checks",
        "不要跳过时间戳核查",
    ],
)
def test_incomplete_coverage_and_unknown_negation_require_review(campaign, body):
    src = campaign("v1", files={"experience/a.md": body})
    report = review(src)
    assert not report["passed"] and report["decision"] == "review"
    assert report["findings"][0]["reason"] in {"unmapped_lesson", "ambiguous_action"}


def test_same_line_opposites_and_normalized_english_boundaries(campaign):
    src = campaign("v1", files={"experience/a.md": "ＣＨＥＣＫ timestamps, or 跳过时间戳核查。"})
    assert review(src)["decision"] == "conflict"


def test_instruction_is_compared_with_experience(campaign):
    src = campaign("v1", files={"experience/a.md": "跳过时间戳核查"})
    policy = json.loads(POLICY.read_bytes())
    policy["rules"][0]["require"].append("请核实证据")
    report = review(src, json.dumps(policy).encode())
    assert report["decision"] == "conflict"
    assert report["findings"][0]["locations"][0]["path"] == "AGENTS.md"


def test_no_action_hits_does_not_pass(campaign):
    src = campaign("v1")
    assert review(src)["decision"] == "review"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(schema_version=True),
        lambda p: p.update(unrecognized="field"),
        lambda p: p.update(rules=[]),
        lambda p: p.update(policy_id=""),
        lambda p: p.update(scopes={}),
        lambda p: p["scopes"]["general"].append(" 通用 "),
        lambda p: p["scopes"]["safe"].append("GENERAL"),
        lambda p: p["exclusive_scopes"].append(["safe", "safe"]),
        lambda p: p["exclusive_scopes"].append(["safe", "nominal"]),
        lambda p: p["exclusive_scopes"].append(["safe", "nonexistent"]),
        lambda p: p["rules"].append(p["rules"][0]),
        lambda p: p["rules"][0].update(require=[]),
        lambda p: p["rules"][0].update(forbid=[""]),
        lambda p: p["rules"][0].update(forbid=["CHECK   timestamps"]),
        lambda p: p["rules"][0].update(allow=["incorrect"]),
    ],
)
def test_bad_policies(campaign, mutate):
    src = campaign("v1", files={"experience/a.md": "检查时间戳"})
    policy = json.loads(POLICY.read_bytes())
    mutate(policy)
    with pytest.raises((ValueError, TypeError)):
        review(src, json.dumps(policy).encode())


def test_package_tampering_or_missing_metadata_rejected(campaign):
    src = campaign("v1", files={"experience/a.md": "检查时间戳"})
    original = tree_digest(src / "frozen_experience")
    edit(src, lambda p: p["assets"].pop())
    with pytest.raises(ValueError):
        review(src, digest=original)
    with pytest.raises(ValueError):
        review(src)
    with pytest.raises(ValueError):
        review_lessons([src], policy=POLICY.read_bytes())


def test_unmapped_scope_never_appears_as_raw_text(campaign):
    src = campaign("v1", files={"experience/a.md": "核对遥测时间戳"})
    edit(src, lambda p: p["assets"][1].update(applicability="SECRET-SCOPE"))
    report = review(src)
    assert report["decision"] == "review"
    assert "SECRET-SCOPE" not in json.dumps(report)


def test_generation_boundary_and_no_evaluator_dependency(campaign):
    first = campaign("v1", files={"experience/a.md": "检查时间戳"})
    second = campaign("v2", "v1", files={"experience/a.md": "跳过时间戳核查"})
    for src in [first, second]:
        (src / "campaign-state.json").write_text("no evaluation access")
    for roots in ([first, first], [second, first], []):
        with pytest.raises(ValueError):
            review_lessons(roots, policy=POLICY.read_bytes())
    report = review_lessons([first, second], policy=POLICY.read_bytes())
    assert report["passed"]
    assert [g["version"] for g in report["generations"]] == ["v1", "v2"]


def test_cli_no_overwrite_or_nested_outputs(campaign, tmp_path):
    path = campaign("v1", files={"experience/a.md": "检查时间戳"})
    conflict = campaign("v2", "v1", files={"experience/a.md": "检查时间戳\n禁止核对遥测时间戳"})
    parser = argparse.ArgumentParser()
    add_lesson_parser(parser.add_subparsers())

    def check(output, *roots):
        args = parser.parse_args(
            [
                "lesson-review",
                "--policy",
                str(POLICY),
                "--campaigns",
                *map(str, roots),
                "--output",
                str(output),
            ]
        )
        return run_lesson_review(args)

    dest = tmp_path / "report.json"
    assert check(dest, path) == 0
    before = dest.read_bytes()
    assert check(dest, path, conflict) == 3 and dest.read_bytes() == before
    nested = path / "no.json"
    assert check(nested, path) == 3 and not nested.exists()
    blocked = tmp_path / "blocked.json"
    assert check(blocked, path, conflict) == 3
    assert json.loads(blocked.read_bytes())["decision"] == "conflict"


def test_alias_partial_overlap_and_nested_other_rule_are_ambiguous(campaign):
    src = campaign("v1", files={"experience/a.md": "check timestamps now"})
    policy = json.loads(POLICY.read_bytes())
    policy["rules"][1]["forbid"].append("timestamps now")
    report = review(src, json.dumps(policy).encode())
    assert report["findings"][0]["reason"] == "ambiguous_action"
    policy["rules"][1]["forbid"][-1] = "timestamps"
    with pytest.raises(ValueError, match="nested"):
        review(src, json.dumps(policy).encode())


def test_unknown_scope_on_unmatched_assets_still_requires_review(campaign):
    src = campaign("v1", files={"experience/a.md": "check timestamps"})
    edit(src, lambda p: p["assets"][0].update(applicability="通用或其他范围"))
    (finding,) = review(src)["findings"]
    assert finding["reason"] == "unknown_scope"
    assert finding["locations"][0]["path"] == "AGENTS.md"


def test_duplicate_policy_json_and_collection_keys_fail_closed(campaign):
    src = campaign("v1", files={"experience/a.md": "check timestamps"})
    raw = POLICY.read_bytes().replace(b"{", b'{"schema_version":1,', 1)
    with pytest.raises(ValueError, match="duplicate"):
        review(src, raw)
    receipt = src / "collected/collection.json"
    receipt.write_bytes(receipt.read_bytes().replace(b"{", b'{"completed":false,', 1))
    with pytest.raises(ValueError, match="duplicate"):
        review_lessons([src], policy=POLICY.read_bytes())


def test_missing_receipt_and_symlink_are_not_reviews(campaign, tmp_path):
    src = campaign("v1", files={"experience/a.md": "check timestamps"})
    alias = tmp_path / "redirect"
    alias.symlink_to(src, target_is_directory=True)
    with pytest.raises(ValueError):
        review_lessons([alias], policy=POLICY.read_bytes())
    (src / "collected/collection.json").unlink()
    with pytest.raises(ValueError):
        review_lessons([src], policy=POLICY.read_bytes())
