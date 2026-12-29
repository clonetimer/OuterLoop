import argparse
import json
import socket
from pathlib import Path

import pytest

from outerloop import make_inspect_runners
from outerloop import provider_preflight as pp
from outerloop.identity import sha256_bytes

CONFIG = {
    "model_spec": "openai-api/lmstudio/qwen-demo",
    "base_url": "http://127.0.0.1:1234/v1",
    "temperature": 0.2,
    "max_output_tokens": 512,
    "context_window": 8192,
    "reserved_tokens": 2048,
}
ENV = {"LMSTUDIO_API_KEY": "test-secret-349", "LMSTUDIO_BASE_URL": CONFIG["base_url"]}
SECRET = ENV["LMSTUDIO_API_KEY"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("preflight attempted external I/O")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)


def _status(report):
    return {c["id"]: c["status"] for c in report["checks"]}


def test_example_and_runner_contract():
    sample = Path(__file__).resolve().parents[1] / "examples" / "local_provider.json"
    assert json.loads(sample.read_bytes()) == CONFIG
    report = pp.check_provider_config(CONFIG)
    assert report["passed"] and not report["real_model_verified"]
    assert report["mode"] == "config_only" and report["external_tokens"] == 6144
    assert _status(report)["network"] == _status(report)["environment"] == "unchecked"
    kwargs = report["runner_kwargs"]
    assert kwargs["model"] == CONFIG["model_spec"]
    assert kwargs["run_kwargs"] == {
        "model_base_url": CONFIG["base_url"],
        "temperature": 0.2,
        "max_tokens": 512,
    }
    assert (
        sha256_bytes(
            json.dumps(kwargs["run_kwargs"], sort_keys=True, separators=(",", ":")).encode()
        )
        == report["run_config_sha256"]
    )
    r0, r1 = make_inspect_runners(
        **kwargs,
        task_factory=lambda *_: None,
        task_fingerprint=lambda *_: "test",
        baseline_instructions="fixed",
        task_revision="v1",
        scorer_revision="r1",
    )
    assert callable(r0) and callable(r1)


def test_workbench_does_not_touch_installation_environment_or_files(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("browser preview accessed local host state")

    with monkeypatch.context() as patch:
        patch.setattr(pp.metadata, "version", forbidden)
        patch.setattr(Path, "read_bytes", forbidden)
        patch.setattr(Path, "is_file", forbidden)
        patch.setattr(pp.os, "environ", None)
        report = pp.check_provider_config(CONFIG)
        invalid = pp.check_provider_config(CONFIG | {"tokenizer_json": "/etc/invalid"})
    assert report["passed"] and not invalid["passed"]
    assert "/etc/invalid" not in json.dumps(invalid)


@pytest.mark.parametrize(
    "fields",
    [
        {"api_key": SECRET},
        {"run_kwargs": {"headers": {"authorization": SECRET}}},
        {"environ": SECRET},
        {"base_url": "http://remote.test/v1"},
        {"base_url": "http://127.0.0.1./v1"},
        {"base_url": "http://127.0.0.1:0/v1"},
        {"base_url": f"https://name:{SECRET}@api.test/v1"},
        {"base_url": f"http://localhost/v1?key={SECRET}"},
        {"base_url": "http://127.0.0.1:1234/v1/chat/completions"},
        {"base_url": "https://localhost:65536/v1"},
        {"base_url": "http://[::1/v1"},
        {"base_url": "https://fake.example\n/v1"},
        {"base_url": "http://localhost:1234/v1#"},
        {"base_url": "http://127.0.0.1:1234/v1?"},
        {"base_url": "https://-bad.host/v1"},
        {"base_url": "https://127.0.0.1@myhost/v1"},
        {"base_url": "https://bad%2ehost/v1"},
        {"base_url": []},
        {"model_spec": "mockllm/model"},
        {"model_spec": "task-bound"},
        {"model_spec": "openai-api/invalid"},
        {"model_spec": "openai-api/../model"},
        {"model_spec": "openai-api/lmstudio/../qwen"},
        {"model_spec": ["invalid"]},
        {"model_spec": "openai-api/lmstudio/sk-test-secret-349"},
        {"temperature": True},
        {"temperature": -0.01},
        {"temperature": 2.001},
        {"temperature": float("nan")},
        {"temperature": float("inf")},
        {"temperature": 10**1000},
        {"temperature": [1]},
        {"context_window": False},
        {"max_output_tokens": -1},
        {"max_output_tokens": 1.0},
        {"reserved_tokens": 512},
        {"reserved_tokens": 8192},
        {"reserved_tokens": True},
        {"model_spec": "openai/model", "base_url": "https://arbitrary.example/v1"},
        {"model_spec": "anthropic/model", "base_url": "https://api.anthropic.com/v1"},
        {
            "model_spec": "anthropic/model",
            "base_url": "https://api.anthropic.com",
            "temperature": 1.1,
        },
        {"tokenizer_sha256": "a" * 64},
        {"tokenizer_id": "test"},
        {"tokenizer_id": "../forbidden", "tokenizer_sha256": "a" * 64},
        {"tokenizer_id": "test", "tokenizer_sha256": "zero"},
    ],
)
def test_reject_malformed_or_secret_input_without_echo(fields):
    result = pp.check_provider_config(CONFIG | fields)
    assert result["passed"] is False and result["runner_kwargs"] is None
    assert "fail" in _status(result).values()
    assert SECRET not in json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("data", [None, [], "unknown", {}, {"foo": "bar"}])
def test_incomplete_config_is_not_a_pass(data):
    assert not pp.check_provider_config(data)["passed"]


@pytest.mark.parametrize(
    "model, url",
    [
        ("openai-api/lmstudio/qwen-8b:Q4_K_M", "http://localhost:1234/v1"),
        ("openai-api/lmstudio/org/qwen:Q4", "http://[::1]:1234/v1/"),
        ("openai-api/team1/qwen", "https://local.example:8080/v1"),
        ("openai/model-name", "https://api.openai.com/v1"),
        ("anthropic/model-name", "https://api.anthropic.com"),
    ],
)
def test_supported_dialects(model, url):
    config = CONFIG | {"model_spec": model, "base_url": url}
    report = pp.check_provider_config(config)
    assert report["passed"] and not report["real_model_verified"]
    assert report["runner_kwargs"]["run_kwargs"]["model_base_url"] == url.rstrip("/")


def _install(monkeypatch, versions=None):
    versions = versions or {"inspect-ai": "0.3.100", "openai": "1.0.0", "anthropic": "0.50.0"}

    def version(name):
        if name not in versions:
            raise pp.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(pp.metadata, "version", version)


def test_host_checks_use_dedicated_environment_without_dereferencing(monkeypatch):
    _install(monkeypatch)
    report = pp.check_provider_host(CONFIG, environ=ENV)
    assert report["mode"] == "host_offline" and report["passed"]
    assert not report["real_model_verified"]
    assert _status(report)["environment"] == "pass"
    assert _status(report)["network"] == "unchecked"
    assert SECRET not in json.dumps(report)
    for env in (
        {},
        {"OPENAI_API_KEY": SECRET},
        ENV | {"LMSTUDIO_API_KEY": " "},
        ENV | {"LMSTUDIO_BASE_URL": "http://localhost:4321/v1"},
    ):
        failed = pp.check_provider_host(CONFIG, environ=env)
        assert not failed["passed"] and _status(failed)["environment"] == "fail"
        assert failed["runner_kwargs"] is None
        assert SECRET not in json.dumps(failed)


@pytest.mark.parametrize(
    "provider,url,env_name",
    [
        ("openai", "https://api.openai.com/v1", "OPENAI"),
        ("anthropic", "https://api.anthropic.com", "ANTHROPIC"),
    ],
)
def test_native_endpoint_cannot_disagree_with_environment(monkeypatch, provider, url, env_name):
    _install(monkeypatch)
    config = CONFIG | {"model_spec": provider + "/example", "base_url": url}
    env = {env_name + "_API_KEY": SECRET}
    assert pp.check_provider_host(config, environ=env)["passed"]
    env[env_name + "_BASE_URL"] = "http://localhost:1234/v1"
    assert not pp.check_provider_host(config, environ=env)["passed"]


@pytest.mark.parametrize(
    "versions",
    [
        {"inspect-ai": "0.3.100"},
        {"inspect-ai": "0.3.99", "openai": "1.0.0"},
        {"inspect-ai": "0.3.100", "openai": "0.9.0"},
        {"openai": "1.0.0"},
    ],
)
def test_missing_or_old_dependencies(monkeypatch, versions):
    _install(monkeypatch, versions)
    report = pp.check_provider_host(CONFIG, environ=ENV)
    assert not report["passed"] and _status(report)["adapters"] == "fail"


def test_cli_rejects_duplicate_fields_without_printing_values(tmp_path, capsys):
    src = tmp_path / "input.json"
    out = tmp_path / "check.json"
    src.write_text('{"api_key":"' + SECRET + '","api_key":"duplicate"}')
    parser = argparse.ArgumentParser()
    pp.add_provider_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["provider-preflight", "--config", str(src), "--output", str(out)])
    assert pp.run_provider_preflight(args) == 3
    assert not out.exists()
    assert SECRET not in str(capsys.readouterr())


def test_cli_offline_report_and_no_overwrite(monkeypatch, tmp_path, capsys):
    _install(monkeypatch)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    src = tmp_path / "local.json"
    src.write_text(json.dumps(CONFIG))
    out = tmp_path / "reports" / "result.json"
    args = argparse.Namespace(config=src, output=out, tokenizer_json=None)
    assert pp.run_provider_preflight(args) == 0
    initial = out.read_bytes()
    report = json.loads(initial)
    assert report["passed"] and not report["real_model_verified"]
    assert report["config_sha256"] == sha256_bytes(src.read_bytes())
    assert pp.run_provider_preflight(args) == 3
    assert initial == out.read_bytes()
    src.write_text(json.dumps(CONFIG | {"base_url": f"https://api.test/v1?{SECRET}"}))
    args.output = tmp_path / "failed.json"
    assert pp.run_provider_preflight(args) == 3
    assert not json.loads(args.output.read_bytes())["passed"]
    assert all(
        SECRET not in x
        for x in (str(capsys.readouterr()), initial.decode(), args.output.read_text())
    )
    assert str(tmp_path) not in initial.decode()


def test_optional_tokenizer_must_be_bound_on_both_sides(tmp_path, monkeypatch):
    _install(monkeypatch)
    src = tmp_path / "tokenizer.json"
    src.write_bytes(b"not a tokenizer")
    valid = CONFIG | {
        "tokenizer_id": "local-v1",
        "tokenizer_sha256": sha256_bytes(src.read_bytes()),
    }
    assert pp.check_provider_config(valid)["passed"]
    for cfg, path in (
        (CONFIG, src),
        (valid, None),
        (valid, src),
        (valid | {"tokenizer_sha256": "0" * 64}, src),
    ):
        result = pp.check_provider_host(cfg, environ=ENV, tokenizer_json=path)
        assert not result["passed"] and _status(result)["tokenizer"] == "fail"
        assert str(tmp_path) not in json.dumps(result)


def test_verified_tokenizer_can_be_loaded_for_budget(tmp_path, monkeypatch):
    tok = pytest.importorskip("tokenizers")
    _install(monkeypatch)
    src = tmp_path / "tokenizer.json"
    tok.Tokenizer(tok.models.WordLevel({"[UNK]": 0}, unk_token="[UNK]")).save(str(src))
    cfg = CONFIG | {"tokenizer_id": "toy", "tokenizer_sha256": sha256_bytes(src.read_bytes())}
    report = pp.check_provider_host(cfg, environ=ENV, tokenizer_json=src)
    assert report["passed"] and _status(report)["tokenizer"] == "pass"
    assert report["tokenizer_sha256"] == cfg["tokenizer_sha256"]
    assert str(tmp_path) not in json.dumps(report)
    assert SECRET not in json.dumps(report)


def test_workbench_api_never_performs_host_checks(monkeypatch):
    from outerloop.workbench_http import _request

    monkeypatch.setattr(pp, "check_provider_host", lambda *_: pytest.fail("host path"))
    result = _request(None, {"op": "preflight", "config": CONFIG})
    assert result == pp.check_provider_config(CONFIG)
    with pytest.raises(ValueError):
        _request(None, {"op": "preflight", "config": CONFIG, "tokenizer_json": "unauthorized"})
    with pytest.raises(TypeError):
        _request(None, {"op": "preflight", "config": "filename"})


def test_misplaced_host_credential_in_model_cannot_appear_in_reports(monkeypatch):
    _install(monkeypatch)
    report = pp.check_provider_host(
        CONFIG | {"model_spec": "openai-api/lmstudio/" + SECRET}, environ=ENV
    )
    assert not report["passed"]
    assert SECRET not in json.dumps(report)


def test_service_alias_matches_inspect_environment_convention(monkeypatch):
    _install(monkeypatch)
    config = CONFIG | {"model_spec": "openai-api/lm-studio/demo"}
    assert pp.check_provider_host(config, environ={"LM_STUDIO_API_KEY": SECRET})["passed"]


def test_routed_cli_does_not_connect_or_echo_secrets(monkeypatch, tmp_path, capsys):
    import sys

    from outerloop.cli import main

    _install(monkeypatch)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    src = tmp_path / "input.json"
    src.write_text(json.dumps(CONFIG))
    out = tmp_path / "output.json"
    argv = ["outerloop", "provider-preflight", "--config", str(src), "--output", str(out)]
    monkeypatch.setattr(sys, "argv", argv)
    assert main() == 0
    assert SECRET not in str(capsys.readouterr())
    assert json.loads(out.read_bytes())["real_model_verified"] is False
