"""Read-only, evidence-based guidance for the offline rehearsal and report exports."""

from __future__ import annotations

import json

from .experiment_compare import compare_experiments
from .identity import sha256_bytes
from .workbench import Workspace
from .workbench_review import _records, lesson_operation


def displayed(run: dict) -> dict:
    # Includes all generations, decisions and the local registry even for read-only inputs
    # that lack a recorded series digest. Never hash fields supplied by the browser.
    payload = json.dumps(run, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {**run, "view_sha256": sha256_bytes(payload.encode())}


def evaluation(ws: Workspace, *, key: str, view_sha256: str, pair: dict | None):
    from .evaluation_report import render_evaluation_report

    with ws.lock:
        current = ws.view(key)
        if displayed(current)["view_sha256"] != view_sha256:
            raise ValueError("版本已变化，请刷新后重新核对")
        compared = None
        if pair is not None:
            if (
                not isinstance(pair, dict)
                or pair.keys()
                != {
                    "reference",
                    "generation",
                    "reference_generation",
                    "left_sha256",
                    "right_sha256",
                }
                or key == pair["reference"]
            ):
                raise ValueError("invalid report selection")
            source = ws.view(pair["reference"])
            if any(type(pair[k]) is not int for k in ("reference_generation", "generation")):
                raise ValueError("invalid generation")
            compared = compare_experiments(
                source["trend"],
                current["trend"],
                left_index=pair["reference_generation"],
                right_index=pair["generation"],
            )
            if any(compared[k]["state_sha256"] != pair[k + "_sha256"] for k in ("left", "right")):
                raise ValueError("版本已变化，请重新对比")
        return {"html": render_evaluation_report(current, compared)}


def _example(ws: Workspace, key: str, count: int):
    run = ws.view(key)
    if run["readonly"] or len(run["trend"]["generations"]) != count:
        raise ValueError("expected a local rehearsal with the correct generation count")
    return run


def _snapshot(run):
    return {
        "active": run["active"],
        "revision": run["revision"],
        "series_sha256": run["trend"]["series"]["state_sha256"],
    }


def _revision(ws: Workspace, base: dict):
    # An index entry only identifies a possible draft. Replay it before counting it.
    for entry in _records(ws.root / base["id"] / "revisions", 4):
        if entry["path"] == "experience/lesson-1.md":
            draft = lesson_operation(
                ws,
                "load_draft",
                key=base["id"],
                generation=4,
                revision=base["revision"],
                draft_id=entry["id"],
            )
            if draft["path"] != entry["path"] or draft["status"] != "pending_review":
                raise ValueError("unexpected practice draft")
            return draft["draft_sha256"]
    return None


def exercise(ws: Workspace, *, base: str, trial: str | None) -> dict:
    """Derive the next action from existing records without recording a user verdict."""
    with ws.lock:
        first = _example(ws, base, 4)
        second = _example(ws, trial, 6) if trial is not None else None
        actions = [row for row in first["history"] if not row["fixture"]]
        approved = bool(
            actions and actions[0]["action"] == "activate" and actions[0]["version"] == "v4"
        )
        rolled_back = approved and any(row["action"] == "rollback" for row in actions[1:])
        draft = _revision(ws, first)
        summary = None
        blocked = False
        if second is not None:
            compared = compare_experiments(
                first["trend"], second["trend"], left_index=4, right_index=6
            )
            summary = {
                k: compared[k]
                for k in (
                    "n_pairs",
                    "mean_delta",
                    "improved",
                    "regressed",
                    "critical_regressions",
                )
            }
            decision = second["trend"]["generations"][-1]["decision"]
            blocked = (
                decision["status"] == "rejected"
                and "historical_critical_regression" in decision["historical_reasons"]
            )
        if not approved:
            step = "approve" if first["pending"] == "v4" else "restart"
        elif not rolled_back:
            step = "rollback"
        elif draft is None:
            step = "draft"
        elif second is None:
            step = "trial"
        else:
            step = "compare" if blocked else "inspect"
        return {
            "schema_version": 1,
            "exercise": "offline_review_v1",
            "synthetic": True,
            "real_model_verified": False,
            "base": _snapshot(first),
            "trial": _snapshot(second) if second else None,
            "approved": approved,
            "rolled_back": rolled_back,
            "draft_sha256": draft,
            "blocked": blocked,
            "comparison": summary,
            "next": step,
        }
