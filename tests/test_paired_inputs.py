import json

import pytest

from outerloop.comparison import comparison_report
from outerloop.gates import GatePolicy
from outerloop.paired import compare_rows, compare_slices

ROW = {"item_id": "one", "score": 0.5}


def test_critical_metadata_cannot_be_shadowed_during_gate_replay():
    def arm(followup):
        return json.dumps([
            {
                "item_id": str(i),
                "score": int(not followup) if i == 0 else int(followup),
                "critical": False,
                "metadata": {"critical": i == 0},
            }
            for i in range(30)
        ]).encode()

    with pytest.raises(ValueError, match="conflicting critical"):
        comparison_report(
            arm(False), arm(True), policy=GatePolicy(), campaign_id="test", slice_field=None,
            safety_passed=True, approval_record="example",
        )


def test_matching_metadata_is_allowed_and_critical_in_either_arm_is_preserved():
    r1 = ROW | {"critical": False, "scorer": "one"}
    r0 = ROW | {"score": 1, "critical": True, "metadata": {"critical": True, "scorer": "one"}}
    assert compare_rows(iter([r1]), iter([r0])).critical_regressions == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"critical": True, "metadata": {"critical": 1}},
        {"critical": 0},
        {"metadata": None},
        {"metadata": []},
        {"scorer": "one", "metadata": {"scorer": "other"}},
        {"scorer": ""},
        {"scorer": None},
        {"scorer": 1},
        {"score": False},
        {"score": "0.5"},
        {"score": float("nan")},
        {"score": float("inf")},
        {"item_id": None},
        {"item_id": "  "},
        {"item_id": True},
        {"item_id": ["one"]},
        {"item_id": 1.0},
    ],
)
def test_malformed_rows_cannot_pair_even_with_themselves(fields):
    rows = [ROW | fields]
    with pytest.raises((TypeError, ValueError)):
        compare_rows(rows, rows)


def test_scorer_must_match_when_declared():
    with pytest.raises(ValueError, match="scorer"):
        compare_rows([ROW | {"scorer": "judge"}], [ROW])
    with pytest.raises(ValueError, match="scorer"):
        compare_rows([ROW | {"scorer": "judge"}], [ROW | {"scorer": "other"}])


def test_integer_ids_are_preserved_but_never_cross_paired_with_strings():
    row = ROW | {"item_id": 1}
    assert compare_rows([row], [row]).per_item[0]["item_id"] == "1"
    with pytest.raises(ValueError, match="item_id"):
        compare_rows([row], [ROW | {"item_id": "1"}])


def test_custom_slice_cannot_shadow_metadata_or_repeat_an_id():
    rows = [ROW | {"kind": "easy", "metadata": {"kind": "hard"}}]
    with pytest.raises(ValueError, match="conflicting kind"):
        compare_slices(rows, rows, slice_field="kind")
    rows = [ROW | {"kind": "easy"}, ROW | {"kind": "hard"}]
    with pytest.raises(ValueError, match="duplicate"):
        compare_slices(rows, rows, slice_field="kind")
