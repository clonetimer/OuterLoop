import json
from importlib.resources import files

import pytest

from outerloop import EvidenceSnapshot, run_campaign
from outerloop.inspect_runtime import _experience_instructions
from outerloop.offline_history import BASE, MODEL, _propose, _scores
from outerloop.token_budget import TokenBudget

POLICY = files("outerloop").joinpath("lesson_policy.json").read_bytes()


def _run(tmp_path, calls, *, policy=POLICY, maximum=10, model=MODEL, digest=None, draft=None):
    def builder(src, destination, r0):
        snapshot = EvidenceSnapshot(src, destination)
        snapshot.add_text("trace.txt", "synthetic observation")
        return snapshot.freeze(
            source_run_id=r0.session_id, task_revision="demo", gold_excluded=True
        )

    def r1(session, root, logs):
        calls.append(session)
        data = _scores(1, _experience_instructions(root))
        if digest:
            data["instructions_sha256"] = digest
        return data

    return run_campaign(
        tmp_path / "run",
        source_run=tmp_path,
        r0_runner=lambda *_: _scores(0, BASE),
        evidence_builder=builder,
        researcher=draft or (lambda e, p: _propose(1, None, e, p)),
        r1_runner=r1,
        lesson_policy=policy,
        token_budget=TokenBudget(
            model_spec=model,
            tokenizer_id="unit",
            max_tokens=maximum,
            reserved_tokens=6,
            encode=lambda text: [1, 2, 3, 4],
        ),
    )


def test_both_preflight_receipts_bound_at_exact_boundary(tmp_path):
    calls = []
    state = _run(tmp_path, calls)
    assert state.status == "completed" and len(calls) == 1
    saved = state.frozen
    assert saved["lesson_review"]["passed"]
    assert saved["lesson_review"]["tree_sha256"] == saved["tree_sha256"]
    assert saved["token_budget"]["remaining_tokens"] == 0
    assert saved["token_budget"]["context_sha256"] == state.r1.instructions_sha256


@pytest.mark.parametrize("case", ["budget", "model", "scope", "conflict"])
def test_preflight_denial_preserves_frozen_evidence_without_r1(tmp_path, case, monkeypatch):
    params = {}
    if case == "budget":
        params["maximum"] = 9
    if case == "model":
        params["model"] = "another-model"
    if case == "scope":
        params["policy"] = POLICY.replace(b"synthetic-telemetry", b"elsewhere")
    if case == "conflict":
        monkeypatch.setattr("outerloop.offline_history.LESSONS", ("检查时间戳。跳过时间戳核查。",))
    calls = []
    with pytest.raises(ValueError):
        _run(tmp_path, calls, **params)
    s = json.loads((tmp_path / "run/campaign-state.json").read_bytes())
    assert not calls and not (tmp_path / "run/R1").exists()
    assert s["status"] == "failed" and s["phase"] == "experience_frozen"
    if case in ("scope", "conflict"):
        assert s["frozen"]["lesson_review"]["decision"] == ("review" if case == "scope" else case)
    if case == "budget":
        assert s["frozen"]["token_budget"]["remaining_tokens"] == -1


def test_token_only_run_must_attest_same_rendered_context(tmp_path):
    with pytest.raises(ValueError, match="instruction digest"):
        _run(tmp_path, [], policy=None, digest="a" * 64)
