import http.client
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from outerloop import RelayConfig, UnixModelRelay


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path):
        super().__init__("localhost")
        self.socket_path = str(socket_path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self.socket_path)


def test_unix_model_relay_filters_tools_and_uses_host_credentials(tmp_path):
    upstream_requests = []

    class UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            body = self.rfile.read(length)
            upstream_requests.append({
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "api_key": self.headers.get("X-Api-Key"),
                "attacker_key": self.headers.get("X-Attacker-Key"),
                "body": json.loads(body),
            })
            response = json.dumps({"ok": True, "model": "frozen-model"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()

    socket_dir = tmp_path / "relay"
    socket_dir.mkdir()
    relay = UnixModelRelay(
        socket_dir / "endpoint.sock",
        RelayConfig(
            upstream_base_url=f"http://127.0.0.1:{upstream.server_port}",
            model_name="frozen-model",
            upstream_headers={
                "Authorization": "Bearer host-secret",
                "X-Api-Key": "host-api-secret",
            },
        ),
    )
    relay_thread = threading.Thread(target=relay.serve_forever, daemon=True)
    relay_thread.start()
    try:
        connection = UnixHTTPConnection(socket_dir / "endpoint.sock")
        body = json.dumps({"model": "frozen-model", "tools": []})
        connection.request(
            "POST",
            "/v1/messages",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer attacker-secret",
                "X-Api-Key": "attacker-api-secret",
                "X-Attacker-Key": "should-not-be-secret",
            },
        )
        response = connection.getresponse()
        assert response.status == 200
        assert json.loads(response.read())["ok"] is True
        connection.close()

        sent = upstream_requests[0]
        assert sent["authorization"] == "Bearer host-secret"
        assert sent["api_key"] == "host-api-secret"
        assert sent["attacker_key"] == "should-not-be-secret"
        assert sent["body"]["model"] == "frozen-model"

        blocked = UnixHTTPConnection(socket_dir / "endpoint.sock")
        blocked.request(
            "POST",
            "/v1/messages",
            body=json.dumps({
                "model": "frozen-model",
                "tools": [{"type": "web_search"}],
            }),
            headers={"Content-Type": "application/json"},
        )
        denied = blocked.getresponse()
        assert denied.status == 403
        denied.read()
        blocked.close()
        assert len(upstream_requests) == 1
    finally:
        relay.shutdown()
        relay_thread.join(timeout=5)
        relay.close()
        upstream.shutdown()
        upstream.server_close()
        upstream_thread.join(timeout=5)
