"""Check Inspect adapter initialization without opening a model connection."""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
from unittest.mock import patch


def main():
    from inspect_ai import eval as inspect_eval
    from inspect_ai.model import GenerateConfig, get_model

    from outerloop.provider_preflight import check_provider_host

    example = Path(__file__).resolve().parents[1] / "examples" / "local_provider.json"
    local = json.loads(example.read_bytes())
    profiles = [
        ("LMSTUDIO", local["model_spec"], local["base_url"]),
        ("OPENAI", "openai/gpt-4o-mini", "https://api.openai.com/v1"),
        ("ANTHROPIC", "anthropic/claude-sonnet-4-5", "https://api.anthropic.com"),
    ]
    offline = AssertionError("adapter attempted to use the network")
    with (
        patch("socket.getaddrinfo", side_effect=offline) as dns,
        patch("socket.socket.connect", side_effect=offline) as connect,
        patch("socket.socket.connect_ex", side_effect=offline) as connect_ex,
    ):
        for prefix, spec, base in profiles:
            config = dict(local, model_spec=spec, base_url=base)
            with patch.dict(os.environ, {prefix + "_API_KEY": "offline-placeholder"}):
                report = check_provider_host(config)
                if not report["passed"] or report["real_model_verified"]:
                    raise AssertionError(f"{prefix} preflight failed")
                runner = report["runner_kwargs"]
                args = runner["run_kwargs"].copy()
                inspect.signature(inspect_eval).bind(tasks=[], model=runner["model"], **args)
                endpoint = args.pop("model_base_url")
                backend = get_model(
                    runner["model"], base_url=endpoint, config=GenerateConfig(**args)
                )
                if backend.config.max_tokens != config["max_output_tokens"]:
                    raise AssertionError(f"{prefix} output limit changed")
                print(f"{prefix} offline adapter initialization PASS")
        for guard in (dns, connect, connect_ex):
            guard.assert_not_called()


if __name__ == "__main__":
    main()
