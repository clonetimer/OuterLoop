"""Zero-dependency test runner for the outer-loop framework.

Covers the locally verifiable subset of the one-hand acceptance checklist:
evidence guards, package freezing, isolation invariants, relay guards,
collection admission, fresh-session rule, paired reporting, and the hard
boundary that shared methods carry no task vocabulary.

Run: python tests/run_all.py
"""

from __future__ import annotations

import ast
import csv
import json
import os
import shutil
import stat
import sys
import tempfile
import traceback
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PROJECT_ROOT = Path(__file__).resolve().parent.parent

from infra.agent_runtime import ExperienceSpec, tree_digest, write_identity
from evolution.skills_evolve.evidence import MAX_EVIDENCE, MAX_FILE, EvidenceSnapshot, within_root
from evolution.skills_evolve.isolation import check_isolation, require_isolation
from evolution.skills_evolve.model_relay import (
    allowed_paths,
    check_base_url,
    forward_headers,
    gateway_target,
    validate_request,
)
from evolution.skills_evolve.runtime import (
    build_evolution_task,
    evolution_job_config,
    freeze_experience,
)
from campaigns.demo.campaign import new_session, require_collection
from campaigns.demo.evolve import GUIDANCE, prepare_evidence
from campaigns.demo.feedback import extract
from tools.verify_pair import analyze


class Failure(AssertionError):
    pass


def eq(a, b, msg: str = "") -> None:
    if a != b:
        raise Failure(f"{msg}: expected {b!r}, got {a!r}")


def truthy(v, msg: str = "") -> None:
    if not v:
        raise Failure(f"{msg}: expected truthy, got {v!r}")


def falsy(v, msg: str = "") -> None:
    if v:
        raise Failure(f"{msg}: expected falsy, got {v!r}")


def raises(exc, fn: Callable, match: str = "") -> None:
    try:
        fn()
    except exc as error:
        if match and match.lower() not in str(error).lower():
            raise Failure(f"exception lacks {match!r}: {error}")
        return
    except Exception as error:  # noqa: BLE001
        raise Failure(f"expected {exc.__name__}, got {type(error).__name__}: {error}")
    raise Failure(f"expected {exc.__name__}, nothing raised")


TESTS: list[tuple[str, Callable]] = []


def test(fn: Callable) -> Callable:
    TESTS.append((fn.__name__, fn))
    return fn


# ---------------------------------------------------------------------------
# Identity layer
# ---------------------------------------------------------------------------


@test
def identity_digest_is_path_and_content_only() -> None:
    import tempfile
    import time

    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        pa, pb = Path(a), Path(b)
        (pa / "x.txt").write_text("hello", encoding="utf-8")
        (pb / "x.txt").write_text("hello", encoding="utf-8")
        os_a, os_b = (pa / "x.txt").stat(), (pb / "x.txt").stat()
        eq(tree_digest(pa), tree_digest(pb), "same content must give same digest")
        (pb / "x.txt").write_text("hello!", encoding="utf-8")
        truthy(tree_digest(pa) != tree_digest(pb), "changed content must change digest")


@test
def identity_write_identity_is_canonical() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "id.json"
        write_identity(p, {"b": 2, "a": 1})
        first = p.read_bytes()
        write_identity(p, {"a": 1, "b": 2})
        eq(p.read_bytes(), first, "key order must not change bytes")


# ---------------------------------------------------------------------------
# EvidenceSnapshot
# ---------------------------------------------------------------------------


def _snapshot(src: Path, dst: Path, **kw) -> EvidenceSnapshot:
    return EvidenceSnapshot(src, dst, **kw)


@test
def evidence_copy_and_freeze() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src, dst = root / "src", root / "ev"
        src.mkdir()
        (src / "a.txt").write_text("hello SECRET_KEY value", encoding="utf-8")
        snap = _snapshot(src, dst, secrets=("SECRET_KEY",))
        text = snap.copy(src / "a.txt", "a.txt", required=True)
        truthy("SECRET_KEY" in text and "SECRET_KEY" not in (dst / "a.txt").read_text())
        receipt = snap.freeze(feedback={"source": "demo"})
        eq(receipt["tree_sha256"], tree_digest(dst))
        eq(receipt["files"]["a.txt"], __import__("hashlib").sha256((dst / "a.txt").read_bytes()).hexdigest())
        truthy(receipt["feedback"] == {"source": "demo"})


@test
def evidence_rejects_unsafe_paths() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src, dst = root / "src", root / "ev"
        src.mkdir()
        snap = _snapshot(src, dst)
        for bad in ("../x.txt", "/abs/x.txt", ".", "evidence.json", "evidence.json/x"):
            raises(ValueError, lambda b=bad: snap.add_text(b, "x"))
        snap.add_text("ok.txt", "x")
        raises(ValueError, lambda: snap.add_text("ok.txt", "y"), "duplicate")


@test
def evidence_symlink_escape_rejected() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src, dst, outside = root / "src", root / "ev", root / "outside.txt"
        src.mkdir()
        outside.write_text("sensitive", encoding="utf-8")
        link = src / "link.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            return  # Windows requires privileges for symlink creation
        snap = _snapshot(src, dst)
        falsy(snap.copy(link, "link.txt"), "symlink must not be copied")
        truthy("link.txt" in snap.omitted)


@test
def evidence_limits_and_non_text() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src = root / "src"
        src.mkdir()
        big = src / "big.txt"
        big.write_text("x" * 5000, encoding="utf-8")
        binary = src / "bin.dat"
        binary.write_bytes(b"\x00\xff\xfe")
        snap = _snapshot(src, root / "ev", max_file=100)
        falsy(snap.copy(big, "big.txt"), "oversized optional must be omitted")
        falsy(snap.copy(binary, "bin.txt"), "binary must be omitted")
        truthy(set(snap.omitted) == {"big.txt", "bin.txt"})
        raises(ValueError, lambda: snap.copy(src / "missing.txt", "m.txt", required=True), "required")
        # required files may exceed the per-file cap, but never the total budget
        tight = _snapshot(src, root / "ev2", max_total=100)
        raises(ValueError, lambda: tight.copy(big, "required_big.txt", required=True), "limit")


@test
def evidence_freeze_guards_identity_and_is_readonly() -> None:
    import stat
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src, dst = root / "src", root / "ev"
        src.mkdir()
        snap = _snapshot(src, dst)
        snap.add_text("a.txt", "x")
        raises(ValueError, lambda: snap.freeze(files={}), "override")
        snap.freeze()
        raises(ValueError, lambda: snap.add_text("b.txt", "y"), "already frozen")
        mode = (dst / "a.txt").stat().st_mode
        falsy(mode & stat.S_IWUSR, "frozen file must not be writable")


# ---------------------------------------------------------------------------
# Runtime and isolation
# ---------------------------------------------------------------------------


@test
def runtime_builds_pinned_task() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        folder = Path(td) / "task"
        info = build_evolution_task(
            folder,
            "registry/image@sha256:" + "a" * 64,
            3600,
            guidance="read only these files",
        )
        toml = (folder / "task.toml").read_text()
        truthy('network_mode = "no-network"' in toml)
        truthy("gpus = 0" in toml and "cpus = 4" in toml)
        truthy("disable = true" in toml)
        truthy("verifier.collect" not in toml or "finish_research" in toml)
        truthy("untrusted data" in info["instruction"])
        raises(
            ValueError,
            lambda: build_evolution_task(Path(td) / "t2", "unpinned:latest", 10, guidance="x"),
            "pinned by digest",
        )
        raises(
            ValueError,
            lambda: build_evolution_task(Path(td) / "t3", "x@sha256:" + "a" * 64, 10, guidance=""),
            "guidance",
        )


@test
def isolation_accepts_valid_job_and_rejects_drift() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        ev = root / "evidence"
        ev.mkdir()
        task = root / "task"
        info = build_evolution_task(task, "x@sha256:" + "a" * 64, 60, guidance="g")
        agent = {
            "base_url": "http://127.0.0.1:8765",
            "kwargs": {"disable_web_search": True},
        }
        job = evolution_job_config(task, ev, agent, "evo", root, 60)
        eq(check_isolation(job, info["task_toml"]), [])
        require_isolation(job, info["task_toml"])

        bad = json.loads(json.dumps(job))
        bad["verifier"]["disable"] = False
        bad["environment"]["mounts"][0]["read_only"] = False
        problems = check_isolation(bad, info["task_toml"])
        truthy(any("verifier" in p for p in problems))
        truthy(any("read-only" in p for p in problems))


@test
def relay_guard_matrix() -> None:
    eq(allowed_paths(False), {"/v1/messages", "/v1/messages/count_tokens"})
    eq(allowed_paths(True), {"/v1/responses"})
    raises(ValueError, lambda: check_base_url(None), "base_url")
    raises(ValueError, lambda: check_base_url("file:///etc/passwd"), "HTTP")
    check_base_url("https://example.com/v1")

    base = {"model": "frozen-model"}
    eq(validate_request(path="/v1/messages", body=base, model_name="frozen-model", codex=False)[0], 200)
    eq(validate_request(path="/v1/responses", body=base, model_name="frozen-model", codex=False)[0], 403)
    eq(validate_request(path="/v1/messages?x=1", body=base, model_name="frozen-model", codex=False)[0], 200)
    eq(validate_request(path="https://evil/v1/messages", body=base, model_name="frozen-model", codex=False)[0], 403)
    eq(validate_request(path="/v1/messages", body=base, model_name="other", codex=False)[0], 403)
    web = {**base, "tools": [{"type": "web_search"}]}
    eq(validate_request(path="/v1/messages", body=web, model_name="frozen-model", codex=False)[0], 403)
    mcp = {**base, "mcp_servers": {"x": {}}}
    eq(validate_request(path="/v1/messages", body=mcp, model_name="frozen-model", codex=False)[0], 403)
    headers = forward_headers({"Host": "x", "Authorization": "Bearer secret", "X-ok": "1"})
    truthy("Authorization" in headers, "auth is forwarded to the model, not logged")
    truthy("Host" not in headers)
    eq(gateway_target("https://x/v1", False), "http://127.0.0.1:8765")


@test
def freeze_experience_seals_and_rejects_bad_packages() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        good = root / "good"
        good.mkdir()
        (good / "AGENTS.md").write_text("# advice\n", encoding="utf-8")
        (good / "skills").mkdir()
        (good / "skills/demo").mkdir()
        (good / "skills/demo/SKILL.md").write_text("---\nname: demo\n---\n", encoding="utf-8")
        out = root / "frozen"
        receipt = freeze_experience(good, out)
        eq(receipt["tree_sha256"], tree_digest(good))
        eq(receipt["files"], 2, "AGENTS.md + SKILL.md")

        bad = root / "bad"
        bad.mkdir()
        (bad / "CLAUDE.md").write_text("x", encoding="utf-8")
        (bad / "extra.txt").write_text("y", encoding="utf-8")
        raises(ValueError, lambda: freeze_experience(bad, root / "frozen_bad"), "unexpected root")

        binary = root / "binary"
        binary.mkdir()
        (binary / "AGENTS.md").write_bytes(b"\x00\xff\xfe")
        raises(ValueError, lambda: freeze_experience(binary, root / "frozen_bin"), "non-text")


@test
def finish_research_refuses_host() -> None:
    from evolution.skills_evolve.finish_research import in_container, stop_writers

    if not in_container():
        raises(RuntimeError, lambda: stop_writers(), "exclusive task container")


# ---------------------------------------------------------------------------
# Campaign gates
# ---------------------------------------------------------------------------


@test
def collection_gate_blocks_incomplete() -> None:
    from campaigns.demo.campaign import require_collection

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "collection.json"
        p.write_text(json.dumps({"completed": False}), encoding="utf-8")
        raises(ValueError, lambda: require_collection(p), "did not complete")
        p.write_text(json.dumps({"completed": True, "errors": []}), encoding="utf-8")
        truthy(require_collection(p)["completed"])


@test
def session_identity_is_fresh() -> None:
    from campaigns.demo.campaign import new_session

    a, b = new_session("R0"), new_session("R1")
    truthy(a != b)
    truthy(a.startswith("R0-") and b.startswith("R1-"))


@test
def feedback_rejects_inconsistent_scores() -> None:
    import tempfile

    from campaigns.demo.feedback import extract

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "f.jsonl"
        good = [
            {"sample_id": "1", "raw_score": 1, "final_accuracy": 0.5, "response": "a" * 100},
            {"sample_id": "2", "raw_score": 0, "final_accuracy": 0.5},
        ]
        p.write_text("\n".join(json.dumps(r) for r in good), encoding="utf-8")
        fb = extract(p)
        eq(fb.summary["n"], 2)
        eq(fb.summary["accuracy"], 0.5)

        bad = [{**good[0], "final_accuracy": 0.9}, good[1]]
        p.write_text("\n".join(json.dumps(r) for r in bad), encoding="utf-8")
        raises(ValueError, lambda: extract(p), "imply")


# ---------------------------------------------------------------------------
# Paired report
# ---------------------------------------------------------------------------


@test
def paired_report_is_row_by_row() -> None:
    import tempfile

    from tools.verify_pair import analyze

    with_ = [
        {"arm": "with", "item_id": "i1", "verdict": "ok", "score": "1"},
        {"arm": "with", "item_id": "i2", "verdict": "bad", "score": "0"},
    ]
    without = [
        {"arm": "without", "item_id": "i1", "verdict": "bad", "score": "0"},
        {"arm": "without", "item_id": "i2", "verdict": "bad", "score": "0"},
    ]
    out = analyze(with_, without)
    eq(out["n_pairs"], 2)
    eq(out["delta"], 0.5)
    eq(len(out["per_item"]), 2)
    truthy("single paired run" in out["verdict_text"])
    raises(ValueError, lambda: analyze(with_, without[:1]), "unpaired")


# ---------------------------------------------------------------------------
# Boundary: shared layer has no task vocabulary
# ---------------------------------------------------------------------------


@test
def shared_layer_has_no_task_vocabulary() -> None:
    banned = ("accuracy", "gsm8k", "math500", "audit", "judge", "cwru", "bearing")
    offenders = {}
    for path in sorted((PROJECT_ROOT / "evolution/skills_evolve").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        words = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                words.append(node.id)
            elif isinstance(node, ast.Attribute):
                words.append(node.attr)
            elif isinstance(node, ast.arg):
                words.append(node.arg)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                words.append(node.value)
        blob = " ".join(words).lower().replace("_", " ").replace(".", " ")
        hits = [w for w in banned if re.search(rf"(?<![a-z0-9]){w}(?![a-z0-9])", blob)]
        if hits:
            offenders[path.name] = hits
    falsy(offenders, f"shared layer leaked task vocabulary: {offenders}")


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


@dataclass
class Report:
    passed: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.passed + len(self.failed)


def main() -> int:
    report = Report()
    for name, fn in TESTS:
        try:
            fn()
        except Exception:  # noqa: BLE001
            report.failed.append((name, traceback.format_exc(limit=3)))
        else:
            report.passed += 1

    for name, tb in report.failed:
        print(f"FAIL  {name}\n      {tb.strip().replace(chr(10), chr(10) + '      ')}")
    print(f"\n{report.passed}/{report.total} passed, {len(report.failed)} failed")
    return 1 if report.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
