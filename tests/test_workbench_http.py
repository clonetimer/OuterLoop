"""Local UI access is separate from the synthetic registry review permission."""

import json
import threading
from http.client import HTTPConnection

import pytest

from outerloop.workbench import Workspace
from outerloop.workbench_http import WorkbenchServer


@pytest.fixture
def server(tmp_path):
    with WorkbenchServer(Workspace(tmp_path)) as service:
        worker = threading.Thread(target=service.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield service
        finally:
            service.shutdown()
            worker.join(timeout=3)


def request(server, path="/api", *, headers=None, data=b'{"op":"list"}'):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    defaults = {
        "Content-Type": "application/json",
        "Origin": "http://" + server.authority,
        "X-OuterLoop": server.secret,
    }
    try:
        connection.request(
            "POST" if data is not None else "GET", path, data, headers=defaults | (headers or {})
        )
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def test_front_page_and_api_are_local_only(server):
    assert server.url.startswith("http://127.0.0.1:")
    code, headers, body = request(server, "/", data=None)
    assert code == 200 and b"</script>" in body and server.secret.encode() not in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"
    assert request(server, "/../README.md", data=None)[0] == 404
    code, _, body = request(server)
    assert code == 200 and json.loads(body) == []


@pytest.mark.parametrize(
    "headers",
    [
        {"X-OuterLoop": ""},
        {"Origin": "null"},
        {"Origin": "http://example.test"},
        {"Host": "example.test"},
        {"Content-Type": "text/plain"},
    ],
)
def test_cross_origin_or_missing_session_cannot_create(server, headers):
    data = b'{"op":"create","name":"test","generations":2,"limit":10}'
    assert request(server, headers=headers, data=data)[0] == 403
    assert not list(server.workspace.root.iterdir())


@pytest.mark.parametrize(
    "data",
    [
        b'{"op":"view","key":"../secret"}',
        b'{"op":"list","op":"list"}',
        b'{"op":"list","path":".."}',
        b'{"op":"attach","path":"/"}',
        b'{"op":"override"}',
    ],
)
def test_invalid_operation_cannot_return_a_file_or_trace(server, data):
    status, _, body = request(server, data=data)
    assert status == 400 and list(json.loads(body)) == ["error"]
    assert str(server.workspace.root).encode() not in body


def test_session_cannot_submit_large_bodies(server):
    assert request(server, data=b"x" * 8193)[0] == 413


@pytest.mark.parametrize("stage", ["headers", "body"])
@pytest.mark.parametrize("error", [BrokenPipeError, ConnectionResetError, ConnectionAbortedError])
def test_disconnection_after_dispatch_never_retries_operation(stage, error, monkeypatch):
    from email.message import Message
    from io import BytesIO
    from types import SimpleNamespace
    from unittest.mock import Mock

    import outerloop.workbench_http as http

    body = b'{"op":"decide"}'
    client = object.__new__(http._Handler)
    client.server = SimpleNamespace(authority="127.0.0.1:1234", secret="session", workspace=object())
    client.headers = Message()
    for key, value in (
        ("Host", client.server.authority),
        ("Origin", "http://" + client.server.authority),
        ("X-OuterLoop", client.server.secret),
        ("Content-Length", str(len(body))),
        ("Content-Type", "application/json"),
    ):
        client.headers[key] = value
    client.path = "/api"
    client.request_version = "HTTP/1.1"
    client.requestline = "POST /api HTTP/1.1"
    client.command = "POST"
    client.rfile = BytesIO(body)
    client.wfile = Mock()
    client.wfile.write.side_effect = [error] if stage == "headers" else [None, error]
    dispatch = Mock(return_value={"active": "v4"})
    monkeypatch.setattr(http, "_request", dispatch)

    client.do_POST()
    dispatch.assert_called_once_with(client.server.workspace, {"op": "decide"})
    assert client.close_connection
    assert client.wfile.write.call_count == (1 if stage == "headers" else 2)
