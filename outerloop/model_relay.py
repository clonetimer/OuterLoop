"""Pure request guards for the frozen model relay; no network server is started here."""

from __future__ import annotations

from urllib.parse import urlsplit

EXCLUDED_HEADERS = {
    "host",
    "content-length",
    "connection",
    "proxy-authorization",
    "proxy-connection",
    "transfer-encoding",
}


def allowed_paths(codex: bool) -> set[str]:
    """Only the selected harness's own model API endpoints are reachable."""
    return {"/v1/responses"} if codex else {"/v1/messages", "/v1/messages/count_tokens"}


def check_base_url(base: str | None) -> None:
    if not base:
        raise ValueError("An explicit model base_url is required for isolated evolution")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Evolution requires an HTTP(S) model endpoint")


def validate_request(
    *,
    path: str,
    body: dict,
    model_name: str,
    codex: bool,
) -> tuple[int, str]:
    """Return (status, reason); status 200 means the request may be forwarded."""
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.path not in allowed_paths(codex):
        return 403, "Only the selected model API is available"
    tools = body.get("tools", [])
    if not isinstance(tools, list) or any(not isinstance(tool, dict) for tool in tools):
        return 400, "Invalid model request"
    if body.get("mcp_servers") or any(
        str(tool.get("type", "")).startswith(("web_", "mcp")) for tool in tools
    ):
        return 403, "Hosted web and MCP tools are unavailable during evolution"
    if body.get("model") != model_name:
        return 403, "Only the frozen research model is available"
    return 200, "ok"


def forward_headers(headers: dict[str, str]) -> dict[str, str]:
    """Strip hop-by-hop and proxy identity headers before forwarding."""
    return {key: value for key, value in headers.items() if key.lower() not in EXCLUDED_HEADERS}


def gateway_target(base: str, codex: bool) -> str:
    check_base_url(base)
    return "http://127.0.0.1:8765" + ("/v1" if codex else "")
