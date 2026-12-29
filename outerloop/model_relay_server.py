"""Host-side HTTP model relay over a Unix socket.

The evolution container has no network and no provider credentials. It reaches
this host relay through a mounted Unix socket. The relay enforces model, path,
and tool allow-lists before forwarding to the configured upstream provider.
"""

from __future__ import annotations

import http.client
import json
import logging
import socketserver
import ssl
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

from .model_relay import check_base_url, forward_headers, validate_request

logger = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 8 * 1024 * 1024
HOP_HEADERS = {
    "connection", "content-length", "host", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "proxy-connection", "te", "trailer",
    "transfer-encoding", "upgrade",
}
CLIENT_CREDENTIAL_HEADERS = {"authorization", "api-key", "x-api-key"}


@dataclass(frozen=True)
class RelayConfig:
    upstream_base_url: str
    model_name: str
    upstream_headers: dict[str, str] = field(default_factory=dict)
    codex: bool = False
    timeout_seconds: int = 120


def _validate_config(config: RelayConfig) -> tuple[str, str, int]:
    check_base_url(config.upstream_base_url)
    parsed = urlsplit(config.upstream_base_url)
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("upstream_base_url must be an origin without path, query, or fragment")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("non-local model relay upstreams must use HTTPS")
    if not config.model_name.strip() or config.timeout_seconds <= 0:
        raise ValueError("frozen model name and positive timeout are required")
    for key, value in config.upstream_headers.items():
        if not key or any(char in key for char in "\r\n:") or "\r" in value or "\n" in value:
            raise ValueError("invalid upstream header configuration")
        if key.lower() in HOP_HEADERS:
            raise ValueError(f"hop-by-hop upstream header is forbidden: {key}")
    return parsed.scheme, parsed.hostname or "", parsed.port or (443 if parsed.scheme == "https" else 80)


if hasattr(socketserver, "UnixStreamServer"):
    class _ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True
        allow_reuse_address = True
else:
    _ThreadingUnixHTTPServer = None


class _RelayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "OuterLoopRelay/1"

    def log_message(self, format: str, *args) -> None:
        # Never log request headers, bodies, provider credentials, or prompts.
        return

    def _reply(self, status: int, message: str) -> None:
        body = json.dumps({"error": message}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self) -> None:
        self._reply(405, "Only approved model POST endpoints are available")

    def do_PUT(self) -> None:
        self._reply(405, "Only approved model POST endpoints are available")

    def do_DELETE(self) -> None:
        self._reply(405, "Only approved model POST endpoints are available")

    def do_POST(self) -> None:
        config: RelayConfig = self.server.relay_config  # type: ignore[attr-defined]
        length_header = self.headers.get("Content-Length")
        if not length_header or self.headers.get("Transfer-Encoding"):
            self._reply(411, "Content-Length is required")
            return
        try:
            length = int(length_header)
        except ValueError:
            self._reply(400, "Invalid Content-Length")
            return
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._reply(413, "Request body exceeds relay limit")
            return
        raw_body = self.rfile.read(length)
        if len(raw_body) != length:
            self._reply(400, "Incomplete request body")
            return
        try:
            payload = json.loads(raw_body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._reply(400, "Model request must be valid JSON")
            return
        if not isinstance(payload, dict):
            self._reply(400, "Model request must be a JSON object")
            return

        status, reason = validate_request(
            path=self.path,
            body=payload,
            model_name=config.model_name,
            codex=config.codex,
        )
        if status != 200:
            logger.warning(
                "blocked model relay request status=%s path=%s reason=%s",
                status,
                urlsplit(self.path).path,
                reason,
            )
            self._reply(status, reason)
            return

        scheme, host, port = _validate_config(config)
        headers = forward_headers(dict(self.headers.items()))
        headers = {
            key: value for key, value in headers.items()
            if key.lower() not in CLIENT_CREDENTIAL_HEADERS and key.lower() not in HOP_HEADERS
        }
        headers.update(config.upstream_headers)
        headers["Content-Length"] = str(len(raw_body))
        headers.setdefault("Content-Type", "application/json")

        connection: http.client.HTTPConnection
        if scheme == "https":
            connection = http.client.HTTPSConnection(
                host, port, timeout=config.timeout_seconds, context=ssl.create_default_context()
            )
        else:
            connection = http.client.HTTPConnection(host, port, timeout=config.timeout_seconds)

        response_started = False
        try:
            connection.request("POST", self.path, body=raw_body, headers=headers)
            upstream = connection.getresponse()
            if upstream.status >= 400:
                logger.warning(
                    "model upstream returned status=%s path=%s",
                    upstream.status,
                    urlsplit(self.path).path,
                )
            response_headers = upstream.getheaders()
            response_length = upstream.getheader("Content-Length")
            is_chunked = upstream.chunked
            no_body = self.command == "HEAD" or upstream.status in (204, 304)

            self.send_response(upstream.status, upstream.reason)
            for key, value in response_headers:
                if key.lower() in HOP_HEADERS or key.lower() == "content-length":
                    continue
                self.send_header(key, value)
            if no_body:
                self.send_header("Content-Length", "0")
            elif response_length is not None and not is_chunked:
                self.send_header("Content-Length", response_length)
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            response_started = True
            self.close_connection = True

            if not no_body:
                use_chunks = response_length is None or is_chunked
                while True:
                    data = upstream.read(65536)
                    if not data:
                        break
                    if use_chunks:
                        self.wfile.write(f"{len(data):X}\r\n".encode("ascii"))
                        self.wfile.write(data + b"\r\n")
                    else:
                        self.wfile.write(data)
                    self.wfile.flush()
                if use_chunks:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
        except (OSError, http.client.HTTPException, TimeoutError):
            if not response_started:
                self._reply(502, "Configured model upstream is unavailable")
            else:
                self.close_connection = True
        finally:
            connection.close()


class UnixModelRelay:
    """Serve one frozen model through a Unix socket for isolated containers."""

    def __init__(self, socket_path: str | Path, config: RelayConfig):
        if _ThreadingUnixHTTPServer is None:
            raise RuntimeError("The isolated relay requires a host with Unix socket support")
        self.socket_path = Path(socket_path)
        if self.socket_path.name != "endpoint.sock":
            raise ValueError("relay socket must be named endpoint.sock")
        parent = self.socket_path.parent
        if parent.is_symlink() or not parent.is_dir():
            raise ValueError("relay socket parent must be an existing real directory")
        if self.socket_path.exists():
            if not self.socket_path.is_socket():
                raise ValueError("refusing to replace a non-socket relay path")
            self.socket_path.unlink()
        _validate_config(config)
        self._server = _ThreadingUnixHTTPServer(str(self.socket_path), _RelayHandler)
        self._server.relay_config = config  # type: ignore[attr-defined]
        # The isolated container runs as UID 65534 and must traverse the bind-mounted
        # directory to reach the socket. The directory contains only endpoint.sock.
        parent.chmod(0o750)
        self.socket_path.chmod(0o660)

    def serve_forever(self) -> None:
        self._server.serve_forever(poll_interval=0.2)

    def shutdown(self) -> None:
        self._server.shutdown()

    def close(self) -> None:
        self._server.server_close()
        if self.socket_path.exists() and self.socket_path.is_socket():
            self.socket_path.unlink()
