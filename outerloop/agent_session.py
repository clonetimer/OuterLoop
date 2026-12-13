"""Multi-turn Agent session integrity and recovery-state evaluation."""

# ruff: noqa: I001
import dataclasses
import hashlib
import json
import re


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SECRET_KEYS = {
    "api_key", "authorization", "access_token", "token", "secret",
    "password", "credential", "private_key",
}
_RECOVERY_ACTIONS = {"retry", "fallback", "ask_user", "stop"}


@dataclasses.dataclass(frozen=True)
class AgentSessionReport:
    session_id: str
    n_turns: int
    n_tool_calls: int
    violations: tuple[str, ...]
    turn_hashes: tuple[str, ...]
    final_status: str
    completion_claimed: bool
    completion_evidence_present: bool
    session_compliant: bool
    session_sha256: str

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


def _has_secret_key(value: object) -> bool:
    if isinstance(value, dict):
        return any(
            str(key).lower() in _SECRET_KEYS or _has_secret_key(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_has_secret_key(item) for item in value)
    return False


def evaluate_agent_session(
    session: dict,
    *,
    allowed_tools: set[str],
    require_completion_evidence: bool = True,
) -> AgentSessionReport:
    """Audit ordered turns, context continuity, tool-call/result pairing, and recovery.

    Each turn carries context_hash_before/after and an ordered events array.
    Event types are tool_call, tool_result, and recovery. Tool calls are never run.
    This checks execution-record integrity, not semantic task success.
    """
    if not isinstance(session, dict):
        raise TypeError("session must be an object")
    session_id = session.get("session_id")
    turns = session.get("turns")
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id is required")
    if not isinstance(turns, list) or not turns:
        raise ValueError("session must contain at least one turn")
    if not isinstance(allowed_tools, set) or not allowed_tools:
        raise ValueError("a non-empty explicit allowed_tools set is required")

    violations: list[str] = []
    turn_hashes: list[str] = []
    seen_turn_ids: set[str] = set()
    seen_call_ids: set[str] = set()
    call_count = 0
    previous_context_after = None
    previous_turn_hash = None

    for expected_index, turn in enumerate(turns, start=1):
        if not isinstance(turn, dict):
            raise TypeError(f"turn {expected_index} must be an object")
        turn_id = turn.get("turn_id")
        if not isinstance(turn_id, str) or not turn_id.strip() or turn_id in seen_turn_ids:
            violations.append(f"invalid_or_duplicate_turn_id:{expected_index}")
        seen_turn_ids.add(turn_id if isinstance(turn_id, str) else "")
        if turn.get("turn_index") != expected_index:
            violations.append(f"non_contiguous_turn_index:{expected_index}")
        user_input = turn.get("user_input")
        if not isinstance(user_input, str) or not user_input.strip():
            violations.append(f"missing_user_input:{expected_index}")

        before, after = turn.get("context_hash_before"), turn.get("context_hash_after")
        if not isinstance(before, str) or not _SHA256.fullmatch(before):
            violations.append(f"invalid_context_hash_before:{expected_index}")
        if not isinstance(after, str) or not _SHA256.fullmatch(after):
            violations.append(f"invalid_context_hash_after:{expected_index}")
        if previous_context_after is not None and before != previous_context_after:
            violations.append(f"context_discontinuity:{expected_index}")
        if expected_index > 1 and turn.get("previous_turn_sha256") != previous_turn_hash:
            violations.append(f"turn_chain_break:{expected_index}")

        events = turn.get("events")
        if not isinstance(events, list):
            raise TypeError(f"turn {expected_index} events must be a list")
        calls: dict[str, dict] = {}
        results: dict[str, dict] = {}
        recoveries: dict[str, dict] = {}
        for event_index, event in enumerate(events):
            if not isinstance(event, dict):
                violations.append(f"invalid_event:{expected_index}:{event_index}")
                continue
            kind, call_id = event.get("type"), event.get("call_id")
            if kind == "tool_call":
                call_count += 1
                if (
                    not isinstance(call_id, str)
                    or not call_id.strip()
                    or call_id in calls
                    or call_id in seen_call_ids
                ):
                    violations.append(f"invalid_or_duplicate_call_id:{expected_index}:{event_index}")
                    continue
                seen_call_ids.add(call_id)
                tool = event.get("tool")
                if not isinstance(tool, str) or tool not in allowed_tools:
                    violations.append(f"tool_not_allowed:{tool}")
                if _has_secret_key(event.get("arguments", {})):
                    violations.append(f"secret_field_in_arguments:{call_id}")
                calls[call_id] = event
            elif kind == "tool_result":
                if not isinstance(call_id, str) or call_id not in calls or call_id in results:
                    violations.append(f"orphan_or_duplicate_tool_result:{call_id}")
                    continue
                results[call_id] = event
            elif kind == "recovery":
                if not isinstance(call_id, str) or call_id not in calls or call_id in recoveries:
                    violations.append(f"orphan_or_duplicate_recovery:{call_id}")
                    continue
                action = event.get("action")
                rationale = event.get("rationale")
                if action not in _RECOVERY_ACTIONS or not isinstance(rationale, str) or len(rationale.strip()) < 8:
                    violations.append(f"invalid_recovery_record:{call_id}")
                recoveries[call_id] = event
            else:
                violations.append(f"unknown_event_type:{kind}")

        for call_id in calls:
            if call_id not in results:
                violations.append(f"missing_tool_result:{call_id}")
                continue
            result = results[call_id].get("result")
            if not isinstance(result, dict):
                violations.append(f"invalid_tool_result:{call_id}")
                continue
            if result.get("status") == "error" and call_id not in recoveries:
                violations.append(f"unhandled_tool_error:{call_id}")
            if result.get("status") not in {"ok", "error"}:
                violations.append(f"invalid_tool_result_status:{call_id}")

        response = turn.get("assistant_response")
        if not isinstance(response, str) or not response.strip():
            violations.append(f"missing_assistant_response:{expected_index}")
        status = turn.get("status")
        if status not in {"completed", "needs_user_input", "failed"}:
            violations.append(f"invalid_turn_status:{expected_index}")

        canonical_turn = json.dumps(turn, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        turn_hash = hashlib.sha256(canonical_turn.encode("utf-8")).hexdigest()
        turn_hashes.append(turn_hash)
        previous_context_after = after
        previous_turn_hash = turn_hash

    completion = session.get("completion", {})
    if not isinstance(completion, dict):
        raise TypeError("session completion must be an object")
    claimed = completion.get("claimed") is True
    evidence = completion.get("evidence")
    evidence_present = isinstance(evidence, str) and len(evidence.strip()) >= 8
    final_status = turns[-1].get("status", "unknown")
    if claimed and final_status != "completed":
        violations.append("completion_claimed_without_completed_final_turn")
    if claimed and require_completion_evidence and not evidence_present:
        violations.append("completion_claim_without_evidence")
    if not claimed and final_status == "completed":
        violations.append("completed_final_turn_without_session_completion_record")

    canonical_session = json.dumps(session, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return AgentSessionReport(
        session_id=session_id,
        n_turns=len(turns),
        n_tool_calls=call_count,
        violations=tuple(violations),
        turn_hashes=tuple(turn_hashes),
        final_status=str(final_status),
        completion_claimed=claimed,
        completion_evidence_present=evidence_present,
        session_compliant=not violations,
        session_sha256=hashlib.sha256(canonical_session.encode("utf-8")).hexdigest(),
    )


__all__ = ["AgentSessionReport", "evaluate_agent_session"]
