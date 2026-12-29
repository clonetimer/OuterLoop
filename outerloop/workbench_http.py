"""Loopback-only, capability-scoped front end for an OuterLoop workspace."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from .comparison import read_json
from .series_html import render_series_html
from .workbench import Workspace
from .workbench_flow import displayed, evaluation, exercise


def _request(workspace: Workspace, data: dict):
    operation = data.pop("op", None)
    if operation == "exercise" and data.keys() == {"base", "trial"}:
        return exercise(workspace, **data)
    if operation == "evaluation" and data.keys() == {"key", "view_sha256", "pair"}:
        return evaluation(workspace, **data)
    if operation == "compare" and data.keys() == {
        "key",
        "reference",
        "generation",
        "reference_generation",
    }:
        from .workbench_review import comparative

        return comparative(workspace, **data)
    if operation in ("lessons", "preview", "save_draft", "load_draft"):
        from .workbench_review import lesson_operation

        return lesson_operation(workspace, operation, **data)
    if operation == "preflight" and data.keys() == {"config"}:
        from .provider_preflight import check_provider_config

        if not isinstance(data["config"], dict):
            raise TypeError("invalid profile")
        return check_provider_config(data["config"])
    if operation == "start" and data.keys() == {"name", "generations", "limit", "budget"}:
        return workspace.start(**data)
    if operation == "jobs" and not data:
        return workspace.jobs.list()
    if operation == "progress" and data.keys() == {"key"}:
        return workspace.jobs.status(data["key"])
    if operation == "stop" and data.keys() == {"key"}:
        return workspace.jobs.stop(data["key"])
    if operation == "list" and not data:
        return workspace.list()
    if operation == "create" and data.keys() == {"name", "generations", "limit"}:
        return displayed(workspace.create(**data))
    if operation == "decide" and data.keys() == {"key", "revision", "action", "version", "note"}:
        return displayed(workspace.decide(**data))
    if operation in ("view", "report") and data.keys() == {"key"}:
        run = workspace.view(data["key"])
        if operation == "report":
            return {"html": render_series_html(run["trend"])}
        return displayed(run)
    raise ValueError("请求无效")


class _Handler(BaseHTTPRequestHandler):
    server_version = "OuterLoop"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def _send(self, code, value):
        is_html = isinstance(value, bytes)
        body = value if is_html else json.dumps(value, allow_nan=False).encode()
        self.send_response(code)
        self.send_header(
            "Content-Type", ("text/html" if is_html else "application/json") + "; charset=utf-8"
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; "
            "script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.send_header("Content-Length", str(len(body)))
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A reload can close the tab after a decision was persisted. Drop
            # only the response to this peer. Never repeat the operation.
            self.close_connection = True

    def _local(self):
        return self.headers.get_all("Host") == [self.server.authority]

    def do_GET(self):
        if self.path != "/" or not self._local():
            return self._send(404, {})
        self._send(200, files("outerloop").joinpath("workbench.html").read_bytes())

    def do_POST(self):
        if (
            not self._local()
            or self.path != "/api"
            or self.headers.get_all("Origin") != ["http://" + self.server.authority]
            or self.headers.get_content_type() != "application/json"
            or self.headers.get("Transfer-Encoding") is not None
            or not secrets.compare_digest(
                self.headers.get("X-OuterLoop", "").encode(), self.server.secret.encode()
            )
        ):
            return self._send(403, {"error": "连接已失效，请重新打开启动窗口中的地址。"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 8192:
                return self._send(413, {"error": "请求长度超出限制"})
            data = read_json(self.rfile.read(length))
            value = _request(self.server.workspace, data)
        except (
            ValueError,
            OSError,
            TypeError,
            KeyError,
            IndexError,
            OverflowError,
            RecursionError,
        ) as exc:
            # Never expose internal paths, request data or evaluation text on errors.
            if isinstance(exc, ValueError) and str(exc).startswith("版本已变化"):
                return self._send(409, {"error": "版本已变化，请刷新后重新审核。"})
            return self._send(400, {"error": "操作未完成。请核对输入、实验记录与当前版本后刷新。"})
        self._send(200, value)


class WorkbenchServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, workspace: Workspace, port: int = 0):
        self.workspace = workspace
        self.secret = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), _Handler)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.authority}/#{self.secret}"


def add_workbench_parser(commands):
    parser = commands.add_parser("workbench", help="open the local experiment workbench")
    parser.add_argument("--workspace", type=Path, default=Path.home() / "OuterLoop" / "experiments")
    parser.add_argument(
        "--attach", type=Path, action="append", default=[], help="read-only series directory"
    )
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=0, help="loopback port (default: automatic)")


def run_workbench(args: argparse.Namespace) -> int:
    try:
        if not 0 <= args.port <= 65535:
            raise ValueError("port must be in [0, 65535]")
        workspace = Workspace(args.workspace, args.attach)
        with WorkbenchServer(workspace, args.port) as server:
            print("OuterLoop   " + server.url, flush=True)
            print("Local session only. Press Ctrl+C to stop.", flush=True)
            if not args.no_browser:
                try:
                    webbrowser.open(server.url)
                except (webbrowser.Error, OSError):
                    print("Open the URL above in a browser.", flush=True)
            try:
                server.serve_forever()
            finally:
                workspace.jobs.close()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as exc:
        print(f"workbench: {exc}", file=sys.stderr)
        return 3
    return 0
