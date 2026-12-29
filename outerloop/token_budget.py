"""Meter the full rendered external context with a trusted, local tokenizer."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .identity import sha256_bytes


@dataclass(frozen=True, kw_only=True)
class TokenBudget:
    """An explicit model binding and allowance for everything outside the external text.

    An injected encoder is trusted code. It must encode all input deterministically
    without truncation, padding or special tokens and return integer token IDs.
    """

    model_spec: str
    tokenizer_id: str
    max_tokens: int
    reserved_tokens: int
    encode: Callable[[str], Sequence[int]] = field(repr=False)
    tokenizer_sha256: str | None = field(init=False, default=None)
    engine: str = field(init=False, default="injected")

    def __post_init__(self) -> None:
        for name in (self.model_spec, self.tokenizer_id):
            if (
                not isinstance(name, str)
                or not name
                or name != name.strip()
                or not name.isprintable()
            ):
                raise ValueError("model_spec and tokenizer_id require explicit identifiers")
        if self.model_spec == "task-bound":
            raise ValueError("token budget requires an explicit model_spec")
        if (
            type(self.max_tokens) is not int
            or type(self.reserved_tokens) is not int
            or not 0 < self.reserved_tokens < self.max_tokens
        ):
            raise ValueError("token budget requires integers 0 < reserved_tokens < max_tokens")
        if not callable(self.encode):
            raise TypeError("supply a trusted local token encoder")

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        *,
        expected_sha256: str,
        model_spec: str,
        tokenizer_id: str,
        max_tokens: int,
        reserved_tokens: int,
    ) -> TokenBudget:
        """Load verified tokenizer.json bytes without any provider or hub lookup."""
        source = Path(path)
        if source.is_symlink() or not source.is_file():
            raise ValueError("tokenizer must be a local regular file")
        raw = source.read_bytes()
        if (
            not isinstance(expected_sha256, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected_sha256)
            or sha256_bytes(raw) != expected_sha256
        ):
            raise ValueError("tokenizer SHA-256 does not match the trusted fingerprint")
        try:
            import tokenizers
        except ImportError as exc:
            raise ValueError("install outerloop[tokens] to read tokenizer.json") from exc
        try:
            tokenizer = tokenizers.Tokenizer.from_buffer(raw)
            # A saved truncation or padding setting changes the true full token count.
            tokenizer.no_truncation()
            tokenizer.no_padding()
        except Exception as exc:
            raise ValueError("cannot load local tokenizer.json") from exc
        if getattr(tokenizer.model, "dropout", None):
            raise ValueError("tokenizer dropout would make the token count nondeterministic")

        result = cls(
            model_spec=model_spec,
            tokenizer_id=tokenizer_id,
            max_tokens=max_tokens,
            reserved_tokens=reserved_tokens,
            encode=lambda text: tokenizer.encode(text, add_special_tokens=False).ids,
        )
        object.__setattr__(result, "tokenizer_sha256", expected_sha256)
        object.__setattr__(result, "engine", f"tokenizers/{tokenizers.__version__}")
        return result

    def _ids(self, text: str) -> tuple[int, ...]:
        try:
            ids = self.encode(text)
            if (
                isinstance(ids, (list, tuple))
                and ids
                and all(type(i) is int and i >= 0 for i in ids)
            ):
                return tuple(ids)
        except Exception:  # noqa: BLE001
            # Encoder errors can contain raw prompts. Never include them in audit records.
            raise ValueError("local tokenizer failed to encode the external context") from None
        raise ValueError("tokenizer must return a nonempty list or tuple of unsigned integer IDs")

    def measure(self, text: str, *, model_spec: str) -> dict:
        """Return the measured receipt even when over budget. Callers must check passed."""
        if model_spec != self.model_spec:
            raise ValueError("token budget model does not match the campaign")
        if not isinstance(text, str) or not text:
            raise ValueError("token metering requires rendered text")
        ids = self._ids(text)
        if ids != self._ids(text):
            raise ValueError("tokenizer must be deterministic")
        remaining = self.max_tokens - self.reserved_tokens - len(ids)
        return {
            "model_spec": model_spec,
            "tokenizer_id": self.tokenizer_id,
            "tokenizer_sha256": self.tokenizer_sha256,
            "engine": self.engine,
            "context_sha256": sha256_bytes(text.encode("utf-8")),
            "token_ids_sha256": sha256_bytes(json.dumps(ids, separators=(",", ":")).encode()),
            "context_tokens": len(ids),
            "reserved_tokens": self.reserved_tokens,
            "max_tokens": self.max_tokens,
            "remaining_tokens": remaining,
            "passed": remaining >= 0,
        }
