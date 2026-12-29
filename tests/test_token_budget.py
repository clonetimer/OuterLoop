"""Exact offline tokenizer checks, from CLI plan through reviewed context import."""

import json
import sys

import pytest
import test_experience_review

from outerloop.cli import main
from outerloop.evidence import EvidenceSnapshot
from outerloop.experience_compose import add_composed_content, compose_experience
from outerloop.identity import sha256_bytes
from outerloop.inspect_runtime import _experience_instructions
from outerloop.token_budget import TokenBudget

campaign = test_experience_review.campaign
MODEL = "mockllm/offline"
A, B = "experience/a.md", "experience/b.md"


def _budget(**options):
    settings = {
        "model_spec": MODEL,
        "tokenizer_id": "synthetic/codepoints",
        "max_tokens": 500,
        "reserved_tokens": 100,
        "encode": lambda text: list(map(ord, text)),
    }
    return TokenBudget(**(settings | options))


def test_exact_limit_and_no_text_in_receipt():
    budget = _budget(max_tokens=5, reserved_tokens=3)
    receipt = budget.measure("飞轮", model_spec=MODEL)
    assert receipt["passed"] is True
    assert receipt["model_spec"] == MODEL
    assert receipt["tokenizer_sha256"] is None
    assert receipt["context_sha256"] == sha256_bytes("飞轮".encode())
    assert receipt["context_tokens"] == 2
    assert receipt["remaining_tokens"] == 0
    assert "飞轮" not in json.dumps(receipt, ensure_ascii=False)
    over = budget.measure("飞轮！", model_spec=MODEL)
    assert over["passed"] is False and over["remaining_tokens"] == -1


@pytest.mark.parametrize(
    "option, value",
    [
        ("max_tokens", 100),
        ("max_tokens", 99),
        ("max_tokens", 500.0),
        ("reserved_tokens", True),
        ("reserved_tokens", -1),
        ("reserved_tokens", 0),
        ("model_spec", "task-bound"),
        ("model_spec", ""),
        ("model_spec", " mockllm/offline"),
        ("tokenizer_id", None),
        ("tokenizer_id", " "),
        ("tokenizer_id", "x\ny"),
        ("encode", None),
    ],
)
def test_invalid_budget(option, value):
    with pytest.raises((TypeError, ValueError)):
        _budget(**{option: value})


@pytest.mark.parametrize("result", [1, None, [], [False], [0.5], [-1], ["one"], [None], "x"])
def test_reject_counts_and_malformed_token_ids(result):
    with pytest.raises(ValueError):
        _budget(encode=lambda _: result).measure("content", model_spec=MODEL)


def test_failing_or_unstable_encoder_never_leaks_content_or_falls_back():
    def fail(text):
        raise RuntimeError(text)

    hidden = "SENSITIVE TEXT"
    with pytest.raises(ValueError) as exc:
        _budget(encode=fail).measure(hidden, model_spec=MODEL)
    assert hidden not in str(exc.value)
    answers = iter(([1], [2]))
    with pytest.raises(ValueError, match="deterministic"):
        _budget(encode=lambda _: next(answers)).measure(hidden, model_spec=MODEL)


def test_model_mismatch_precedes_encoding():
    def forbidden(text):
        pytest.fail("wrong model used")

    with pytest.raises(ValueError, match="model"):
        _budget(encode=forbidden).measure("x", model_spec="mockllm/wrong")


def test_composition_full_renderer_and_protected_asset_limits(campaign, tmp_path):
    source = campaign("v1", files={A: "核查指令", B: "检查结果"})
    full = _experience_instructions(source / "frozen_experience")
    exact = _budget(max_tokens=len(full) + 100)
    plan = compose_experience(
        [source], output=tmp_path / "exact", max_context_bytes=1000, token_budget=exact
    )
    assert plan["token_budget"] == exact.measure(full, model_spec=MODEL)
    assert plan["token_budget"]["remaining_tokens"] == 0
    assert plan["token_budget"]["context_tokens"] < plan["context_bytes"]
    assert plan["token_budget"]["context_sha256"] == plan["context_sha256"]

    tight = _budget(max_tokens=len(full) + 99)
    dest = tmp_path / "too-small"
    for options in ({}, {"fit_budget": True, "protect": [A, B]}):
        with pytest.raises(ValueError, match="budget"):
            compose_experience(
                [source], output=dest, max_context_bytes=1000, token_budget=tight, **options
            )
        assert not dest.exists()

    plan = compose_experience(
        [source],
        output=dest,
        max_context_bytes=1000,
        token_budget=tight,
        fit_budget=True,
        prefer=[B],
    )
    assert set(plan["retained"]) == {"AGENTS.md", B}
    assert plan["omitted"] == [{"path": A, "reason": "token_budget"}]
    assert plan["token_budget"] == tight.measure(
        _experience_instructions(dest / "current_content"), model_spec=MODEL
    )


def test_no_model_mismatch_or_implicit_tokenizer_error_recovery(campaign, tmp_path):
    source = campaign("v1", files={A: "fail on this"})
    dest = tmp_path / "draft"

    def fail_optional(text):
        return [] if "fail on this" in text else [1]

    for budget in (_budget(model_spec="other"), _budget(encode=fail_optional)):
        with pytest.raises(ValueError):
            compose_experience(
                [source], output=dest, max_context_bytes=1000, token_budget=budget, fit_budget=True
            )
        assert not dest.exists()


def test_reviewed_token_plan_cannot_drop_or_change_encoder(campaign, tmp_path):
    source = campaign("v1")
    dest = tmp_path / "draft"
    compose_experience([source], output=dest, max_context_bytes=1000, token_budget=_budget())
    snapshot = EvidenceSnapshot(tmp_path, tmp_path / "new")
    opts = {
        "expected_plan_sha256": sha256_bytes((dest / "plan.json").read_bytes()),
        "expected_parent_version": "v1",
    }
    for budget in (
        None,
        _budget(max_tokens=501),
        _budget(tokenizer_id="different"),
        _budget(encode=lambda t: [1] * len(t)),
    ):
        with pytest.raises(ValueError, match="token"):
            add_composed_content(snapshot, dest, token_budget=budget, **opts)
        assert not list(snapshot.destination.iterdir())
    add_composed_content(snapshot, dest, token_budget=_budget(), **opts)
    assert (snapshot.destination / "current_content/AGENTS.md").is_file()


def test_tokenizer_file_and_pin_are_checked_before_loading(tmp_path):
    source = tmp_path / "tokenizer.json"
    source.write_bytes(b"invalid tokenizer")
    opts = {
        "model_spec": MODEL,
        "tokenizer_id": "local",
        "max_tokens": 4096,
        "reserved_tokens": 256,
    }
    with pytest.raises(ValueError, match="fingerprint"):
        TokenBudget.from_file(source, expected_sha256="0" * 64, **opts)
    link = tmp_path / "linked"
    link.symlink_to(source)
    digest = sha256_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="regular"):
        TokenBudget.from_file(link, expected_sha256=digest, **opts)
    with pytest.raises(ValueError, match="tokenizer.json"):
        TokenBudget.from_file(source, expected_sha256=digest, **opts)


def test_optional_package_absence_never_uses_a_heuristic(monkeypatch, tmp_path):
    source = tmp_path / "tokenizer.json"
    source.write_bytes(b"{}")
    monkeypatch.setitem(sys.modules, "tokenizers", None)
    with pytest.raises(ValueError, match="outerloop"):
        TokenBudget.from_file(
            source,
            expected_sha256=sha256_bytes(b"{}"),
            model_spec=MODEL,
            tokenizer_id="t",
            max_tokens=100,
            reserved_tokens=10,
        )


def test_cli_incomplete_policy_rejected(campaign, tmp_path, monkeypatch):
    source = campaign("v1")
    out = tmp_path / "draft"
    base = [
        "outerloop",
        "experience-compose",
        "--campaigns",
        str(source),
        "--output",
        str(out),
        "--max-context-bytes",
        "4096",
    ]
    for option in ("--tokenizer-json", "--reserved-tokens", "--max-tokens"):
        monkeypatch.setattr(sys, "argv", [*base, option, "10"])
        assert main() == 3
        assert not out.exists()


def test_real_tokenizer_engine_cli_counts_untruncated_unpadded_text(
    campaign, tmp_path, monkeypatch, capsys
):
    t = pytest.importorskip("tokenizers")
    from tokenizers import models, pre_tokenizers, processors

    source = campaign("v1", files={A: "check this evidence"})
    tokenizer = t.Tokenizer(models.WordLevel({"[UNK]": 0, "evidence": 1}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.post_processor = processors.TemplateProcessing(
        single="[CLS] $A", special_tokens=[("[CLS]", 2)]
    )
    text = _experience_instructions(source / "frozen_experience")
    expected = tokenizer.encode(text, add_special_tokens=False).ids
    assert len(expected) > 3
    tokenizer.enable_truncation(3)
    tokenizer.enable_padding(length=64)
    file = tmp_path / "tokenizer.json"
    tokenizer.save(str(file))
    digest = sha256_bytes(file.read_bytes())
    out = tmp_path / "draft"
    args = [
        "outerloop",
        "experience-compose",
        "--campaigns",
        str(source),
        "--output",
        str(out),
        "--max-context-bytes",
        "4096",
        "--reserved-tokens",
        "100",
        "--model-spec",
        MODEL,
        "--tokenizer-id",
        "fixture/word-level",
        "--tokenizer-json",
        str(file),
        "--tokenizer-sha256",
        digest,
        "--max-tokens",
        str(len(expected) + 99),
    ]
    monkeypatch.setattr(sys, "argv", args)
    assert main() == 3 and not out.exists()
    args[-1] = str(len(expected) + 100)
    assert main() == 0
    assert f"context_tokens={len(expected)}" in capsys.readouterr().out
    record = json.loads((out / "plan.json").read_bytes())["token_budget"]
    assert record["engine"] == f"tokenizers/{t.__version__}"
    assert record["tokenizer_sha256"] == digest
    assert record["context_tokens"] == len(expected) and record["remaining_tokens"] == 0
    assert record["token_ids_sha256"] == sha256_bytes(
        json.dumps(expected, separators=(",", ":")).encode()
    )
    assert str(file) not in json.dumps(record)


def test_rejects_stochastic_native_tokenizer(tmp_path):
    t = pytest.importorskip("tokenizers")
    from tokenizers import models

    tokenizer = t.Tokenizer(models.BPE(vocab={"a": 0}, merges=[], dropout=0.1))
    path = tmp_path / "stochastic.json"
    tokenizer.save(str(path))
    with pytest.raises(ValueError, match="dropout"):
        TokenBudget.from_file(
            path,
            expected_sha256=sha256_bytes(path.read_bytes()),
            model_spec=MODEL,
            tokenizer_id="unstable",
            max_tokens=100,
            reserved_tokens=50,
        )


def test_token_budget_cannot_override_byte_limit(campaign, tmp_path):
    root = campaign("v1")
    dest = tmp_path / "draft"
    with pytest.raises(ValueError, match="budget"):
        compose_experience([root], output=dest, max_context_bytes=1, token_budget=_budget())
    assert not dest.exists()
