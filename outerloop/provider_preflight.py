"""Offline configuration checks for Inspect evaluation runners. Never starts a provider."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit

from .comparison import read_json
from .identity import sha256_bytes
from .model_relay import check_base_url
from .token_budget import TokenBudget

_FIELDS = {
    "model_spec",
    "base_url",
    "temperature",
    "context_window",
    "max_output_tokens",
    "reserved_tokens",
}
_TOKEN_FIELDS = {"tokenizer_id", "tokenizer_sha256"}
_NATIVE = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}
_LABELS = {
    "schema": "配置字段",
    "model": "模型标识",
    "endpoint": "接口地址",
    "sampling": "采样参数",
    "budget": "上下文预留",
    "tokenizer_pin": "分词器标识",
    "adapters": "适配器安装",
    "environment": "凭据与环境",
    "tokenizer": "本地分词器",
    "network": "真实调用",
}


def _model(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str) or len(value) > 256:
        return None
    parts = value.split("/")
    name = parts[0]
    if name == "openai-api" and len(parts) >= 3:
        slug = parts[1]
        if (
            len(slug) > 32
            or not re.fullmatch("[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*", slug)
            or slug in _NATIVE
        ):
            return None
        identifiers = parts[2:]
    elif name in _NATIVE and len(parts) >= 2:
        slug, identifiers = name, parts[1:]
    else:
        return None
    if any(
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+-]*", field)
        or field.lower().startswith(("sk-", "sk_", "ghp_", "api_key"))
        for field in identifiers
    ):
        return None
    return name, slug.upper().replace("-", "_")


def _endpoint(value: object, provider: str) -> str | None:
    if (
        not isinstance(value, str)
        or len(value) > 320
        or not value.isascii()
        or re.search(r"[\x00-\x20\x7f?#@%\\]", value)
    ):
        return None
    try:
        check_base_url(value)
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if not host or port == 0 or parsed.netloc.endswith(":"):
        return None
    if host == "::1":
        if parsed.netloc != "[::1]" + (f":{port}" if port else ""):
            return None
    elif len(host) > 253 or not all(
        re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split(".")
    ):
        return None
    normalized = value.removesuffix("/")
    if provider in _NATIVE:
        return normalized if normalized == _NATIVE[provider] else None
    if parsed.scheme == "http" and host not in {"127.0.0.1", "localhost", "::1"}:
        return None
    return normalized if parsed.path in {"/v1", "/v1/"} else None


def _check(code: str, ok: bool | None, message: str) -> dict:
    status = "unchecked" if ok is None else ("pass" if ok else "fail")
    return {"id": code, "label": _LABELS[code], "status": status, "message": message}


def check_provider_config(config: dict) -> dict:
    """Workbench entry point. Data only, including on malformed or untrusted input."""
    cfg = config if isinstance(config, dict) else {}
    schema = cfg.keys() in (_FIELDS, _FIELDS | _TOKEN_FIELDS)
    model = _model(cfg.get("model_spec"))
    provider, prefix = model or ("", "")
    base = _endpoint(cfg.get("base_url"), provider)
    temp = cfg.get("temperature")
    upper = 1 if provider == "anthropic" else 2
    sampling = type(temp) in (int, float) and 0 <= temp <= upper
    output, reserve, window = (
        cfg.get(key) for key in ("max_output_tokens", "reserved_tokens", "context_window")
    )
    budget = all(type(x) is int for x in (output, reserve, window)) and (
        0 < output < reserve < window <= 2**31 - 1
    )
    tokens = bool(cfg.keys() & _TOKEN_FIELDS)
    pin = (
        isinstance(cfg.get("tokenizer_id"), str)
        and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", cfg["tokenizer_id"]))
        and isinstance(cfg.get("tokenizer_sha256"), str)
        and bool(re.fullmatch(r"[0-9a-f]{64}", cfg["tokenizer_sha256"]))
    )
    hint = (
        f"请使用 {_NATIVE[provider]}。"
        if provider in _NATIVE
        else "兼容接口需以 /v1 结尾。仅回环地址可用 HTTP，请勿填入密钥或查询参数。"
    )
    checks = [
        _check(
            "schema",
            schema,
            "配置字段完整。" if schema else "请使用示例字段，不要添加密钥、请求头或文件路径。",
        ),
        _check(
            "model",
            model is not None,
            "符合 Inspect 模型标识格式。"
            if model
            else "填写 openai-api/lmstudio/模型ID、openai/模型ID 或 anthropic/模型ID。",
        ),
        _check("endpoint", base is not None, "接口格式符合要求，尚未连接。" if base else hint),
        _check(
            "sampling",
            sampling,
            "温度在预检范围内。" if sampling else f"请将采样温度设为 0 至 {upper} 之间的数值。",
        ),
        _check(
            "budget",
            budget,
            "预留已覆盖输出，并留有任务与模板空间。"
            if budget
            else "请填入正整数，输出上限须小于预留量，预留量须小于上下文总量。",
        ),
        _check(
            "tokenizer_pin",
            pin if tokens else None,
            ("标识和指纹格式有效。" if pin else "请一起提供分词器标识和 64 位小写 SHA-256。")
            if tokens
            else "未指定分词器，实际输入用量未知。",
        ),
    ]
    passed = all(c["status"] != "fail" for c in checks)
    checks.extend(
        [
            _check("adapters", None, "请在评测主机运行命令行预检。"),
            _check(
                "environment",
                None,
                f"在评测主机设置适配器变量 {prefix}_API_KEY。" if model else "先确认模型标识。",
            ),
            _check("tokenizer", None, "网页不读取本地文件。"),
            _check("network", None, "未连接模型，无法判断服务可达性、模型质量或实际用量。"),
        ]
    )
    runner = digest = None
    if passed:
        kwargs = {"model_base_url": base, "temperature": temp, "max_tokens": output}
        runner = {"model": cfg["model_spec"], "run_kwargs": kwargs}
        digest = sha256_bytes(json.dumps(kwargs, sort_keys=True, separators=(",", ":")).encode())
    return {
        "schema_version": 1,
        "mode": "config_only",
        "passed": passed,
        "checks": checks,
        "external_tokens": window - reserve if budget else None,
        "runner_kwargs": runner,
        "run_config_sha256": digest,
        "real_model_verified": False,
    }


def _installed(name: str, minimum: tuple[int, int, int]) -> bool:
    """Conservatively check stable release metadata without importing the provider."""
    try:
        version = metadata.version(name)
        match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.post\d+)?", version)
        return bool(match and tuple(map(int, match.groups("0"))) >= minimum)
    except (OSError, TypeError, ValueError, metadata.PackageNotFoundError):
        return False


def check_provider_host(
    config: dict, *, environ: Mapping[str, str] | None = None, tokenizer_json: Path | None = None
) -> dict:
    """Trusted CLI entry point. No config field can select a file to open."""
    report = check_provider_config(config)
    report["mode"] = "host_offline"
    if not report["passed"]:
        return report
    provider, prefix = _model(config["model_spec"])
    sdk, minimum = ("anthropic", (0, 50, 0)) if provider == "anthropic" else ("openai", (1, 0, 0))
    installed = _installed("inspect-ai", (0, 3, 100)) and _installed(sdk, minimum)
    env = os.environ if environ is None else environ
    key = env.get(prefix + "_API_KEY")
    endpoint = env.get(prefix + "_BASE_URL")
    explicit = report["runner_kwargs"]["run_kwargs"]["model_base_url"]
    matching = endpoint is None or _endpoint(endpoint, provider) == explicit
    credentials = isinstance(key, str) and bool(key) and key == key.strip() and key.isprintable()
    # Reject a credential accidentally pasted as a model ID or host. A short
    # local placeholder may legitimately match the service prefix itself.
    if credentials:
        identifier = config["model_spec"].split("/", 2 if provider == "openai-api" else 1)[-1]
        if key == identifier or (len(key) >= 8 and (key in identifier or key in explicit)):
            credentials = False
    updates = [
        _check(
            "adapters",
            installed,
            "已找到所需适配器的版本信息。"
            if installed
            else f"请安装或检查 outerloop[inspect,inspect-{sdk}]。",
        ),
        _check(
            "environment",
            credentials and matching,
            "已设置凭据变量，未发送验证请求。"
            if credentials and matching
            else f"请设置 {prefix}_API_KEY，并检查 {prefix}_BASE_URL 与配置是否一致。",
        ),
    ]
    if "tokenizer_id" in config and tokenizer_json is not None:
        try:
            budget = TokenBudget.from_file(
                tokenizer_json,
                expected_sha256=config["tokenizer_sha256"],
                model_spec=config["model_spec"],
                tokenizer_id=config["tokenizer_id"],
                max_tokens=config["context_window"],
                reserved_tokens=config["reserved_tokens"],
            )
            budget.measure("OuterLoop 离线分词预检", model_spec=config["model_spec"])
            report["tokenizer_sha256"] = budget.tokenizer_sha256
            updates.append(_check("tokenizer", True, "指纹与本地分词样例校验通过。"))
        except (OSError, ValueError, TypeError):
            updates.append(
                _check("tokenizer", False, "请检查本地文件、独立指纹和 outerloop[tokens] 的安装。")
            )
    elif "tokenizer_id" in config or tokenizer_json is not None:
        updates.append(
            _check(
                "tokenizer",
                False,
                "请同时指定配置中的标识、独立 SHA-256 和命令行 --tokenizer-json。",
            )
        )
    else:
        updates.append(_check("tokenizer", None, "未设置本地分词器，未核验实际 Token 用量。"))
    indexed = {c["id"]: c for c in updates}
    report["checks"] = [indexed.get(c["id"], c) for c in report["checks"]]
    if any(c["status"] == "fail" for c in updates):
        report.update(passed=False, runner_kwargs=None, run_config_sha256=None)
    return report


def add_provider_parser(commands):
    parser = commands.add_parser("provider-preflight", help="offline Inspect provider checks")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--tokenizer-json", type=Path)
    parser.add_argument("--output", type=Path, required=True)


def run_provider_preflight(args: argparse.Namespace) -> int:
    try:
        if (
            args.config.is_symlink()
            or not args.config.is_file()
            or args.config.stat().st_size > 16384
        ):
            raise ValueError("invalid config")
        if (
            args.tokenizer_json is not None
            and args.tokenizer_json.resolve() == args.output.resolve()
        ):
            raise ValueError("output cannot replace tokenizer")
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("refusing overwrite")
        raw = args.config.read_bytes()
        config = read_json(raw)
        report = check_provider_host(config, tokenizer_json=args.tokenizer_json)
        if report["runner_kwargs"]:
            report["config_sha256"] = sha256_bytes(raw)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError, TypeError, RecursionError):
        print(
            "provider-preflight: check input JSON and file paths, use a new output file",
            file=sys.stderr,
        )
        return 3
    failed = [c["id"] for c in report["checks"] if c["status"] == "fail"]
    print("host_offline real_model_verified=false failed=" + (",".join(failed) or "none"))
    return 3 if failed else 0
