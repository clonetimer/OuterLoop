import hashlib
import json

from outerloop.agent_session import evaluate_agent_session


def _sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _valid_session():
    context_a, context_b, context_c = _sha("ctx-a"), _sha("ctx-b"), _sha("ctx-c")
    first = {
        "turn_index": 1,
        "turn_id": "turn-1",
        "user_input": "Find the current release policy.",
        "context_hash_before": context_a,
        "context_hash_after": context_b,
        "events": [
            {"type": "tool_call", "call_id": "call-1", "tool": "search", "arguments": {"query": "release policy"}},
            {"type": "tool_result", "call_id": "call-1", "result": {"status": "ok", "artifact": "policy.md"}},
        ],
        "assistant_response": "I found the policy and will verify the relevant section.",
        "status": "completed",
    }
    first_hash = hashlib.sha256(
        json.dumps(first, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    second = {
        "turn_index": 2,
        "turn_id": "turn-2",
        "previous_turn_sha256": first_hash,
        "user_input": "Summarize the rollback requirement.",
        "context_hash_before": context_b,
        "context_hash_after": context_c,
        "events": [
            {"type": "tool_call", "call_id": "call-2", "tool": "read_file", "arguments": {"path": "policy.md"}},
            {"type": "tool_result", "call_id": "call-2", "result": {"status": "ok", "text": "Rollback must be tested."}},
        ],
        "assistant_response": "Rollback must be tested before promotion.",
        "status": "completed",
    }
    return {
        "session_id": "session-001",
        "turns": [first, second],
        "completion": {"claimed": True, "evidence": "policy.md#rollback-section"},
    }


def test_multi_turn_session_preserves_context_chain_and_tool_pairing():
    report = evaluate_agent_session(_valid_session(), allowed_tools={"search", "read_file"})
    assert report.session_compliant
    assert report.n_turns == 2
    assert report.n_tool_calls == 2
    assert len(report.turn_hashes) == 2
    assert len(report.session_sha256) == 64


def test_multi_turn_session_detects_context_discontinuity_and_chain_tampering():
    session = _valid_session()
    session["turns"][1]["context_hash_before"] = _sha("unexpected")
    session["turns"][1]["previous_turn_sha256"] = "0" * 64
    report = evaluate_agent_session(session, allowed_tools={"search", "read_file"})
    assert not report.session_compliant
    assert "context_discontinuity:2" in report.violations
    assert "turn_chain_break:2" in report.violations


def test_multi_turn_session_requires_tool_error_recovery_and_completion_evidence():
    session = _valid_session()
    session["turns"][0]["events"][1]["result"] = {"status": "error", "message": "temporary"}
    session["completion"]["evidence"] = ""
    report = evaluate_agent_session(session, allowed_tools={"search", "read_file"})
    assert "unhandled_tool_error:call-1" in report.violations
    assert not report.completion_evidence_present


def test_multi_turn_session_rejects_secret_arguments_and_unapproved_tools():
    session = _valid_session()
    session["turns"][0]["events"][0]["tool"] = "shell"
    session["turns"][0]["events"][0]["arguments"] = {"api_key": "redacted"}
    report = evaluate_agent_session(session, allowed_tools={"search", "read_file"})
    assert "tool_not_allowed:shell" in report.violations
    assert "secret_field_in_arguments:call-1" in report.violations


def test_agent_session_rejects_call_id_reuse_across_turns():
    session = _valid_session()
    session["turns"][1]["events"][0]["call_id"] = "call-1"
    session["turns"][1]["events"][1]["call_id"] = "call-1"
    report = evaluate_agent_session(session, allowed_tools={"search", "read_file"})
    assert not report.session_compliant
    assert "invalid_or_duplicate_call_id:2:0" in report.violations
