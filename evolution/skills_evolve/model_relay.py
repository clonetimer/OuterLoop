"""Restricted model channel and its request-level guard.

The upstream relay forwards one frozen model over a Unix socket. This port
keeps the *guard semantics* (path allowlist, model-name check, hosted tool
rejection, no credential/body logging) as pure functions that can be tested
offline on Windows, plus the equivalent socket forwarder text used in a
Linux container. Nothing here persists auth headers or request bodies.
"""

from __future__ import annotations

from urllib.parse import urlsplit

REMOTE_PROXY = """import socket, socketserver, threading
class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
            upstream.connect('/run/model-api/endpoint.sock')
            def copy(source, target):
                try:
                    while data := source.recv(65536): target.sendall(data)
                except OSError: pass
                finally:
                    try: target.shutdown(socket.SHUT_WR)
                    except OSError: pass
            sender=threading.Thread(target=copy,args=(self.request,upstream),daemon=True)
            sender.start()
            copy(upstream,self.request)
class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True
with Server(('127.0.0.1',8765),Relay) as server: server.serve_forever()
"""

EXCLUDED_HEADERS = {
    "host",
    "content-length",
    "connection",
    "proxy-authorization",
    "proxy-connection",
    "transfer-encoding",
}


def allowed_paths(codex: bool) -> set[str]:
    """Only the selected harness's own endpoints are reachable."""
    return {"/v1/responses"} if codex else {"/v1/messages", "/v1/messages/count_tokens"}


def check_base_url(base: str | None) -> None:
    """Evolution requires an explicit HTTP(S) endpoint."""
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
    """Return ``(status, reason)``. 200 means the request may be forwarded."""
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.path not in allowed_paths(codex):
        return 403, "Only the selected model API is available"

    tools = body.get("tools", [])
    if not isinstance(tools, list) or any(not isinstance(t, dict) for t in tools):
        return 400, "Invalid model request"
    if body.get("mcp_servers") or any(
        str(tool.get("type", "")).startswith(("web_", "mcp")) for tool in tools
    ):
        return 403, "Hosted web and MCP tools are unavailable during evolution"
    if body.get("model") != model_name:
        return 403, "Only the frozen research model is available"
    return 200, "ok"


def forward_headers(headers: dict[str, str]) -> dict[str, str]:
    """Strip hop-by-hop and identity headers before forwarding."""
    return {k: v for k, v in headers.items() if k.lower() not in EXCLUDED_HEADERS}


def gateway_target(base: str, codex: bool) -> str:
    """The rewritten endpoint injected into the isolated agent."""
    return "http://127.0.0.1:8765" + ("/v1" if codex else "")


__all__ = [
    "REMOTE_PROXY",
    "EXCLUDED_HEADERS",
    "allowed_paths",
    "check_base_url",
    "validate_request",
    "forward_headers",
    "gateway_target",
]
