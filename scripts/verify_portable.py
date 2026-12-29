"""Exercise a trusted, unpacked zipapp in an isolated local process, with no site packages."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
import threading
from http.client import HTTPConnection
from pathlib import Path


def _check(condition: bool):
    if not condition:
        raise ValueError("unexpected portable workbench result")


def _exercise(server):
    def request(op=None, **fields):
        client = HTTPConnection("127.0.0.1", server.server_port, timeout=90)
        try:
            if op is None:
                client.request("GET", "/")
            else:
                client.request(
                    "POST",
                    "/api",
                    json.dumps({"op": op, **fields}),
                    headers={
                        "X-OuterLoop": server.secret,
                        "Content-Type": "application/json",
                        "Origin": "http://" + server.authority,
                    },
                )
            response = client.getresponse()
            _check(response.status == 200)
            raw = response.read()
            return json.loads(raw) if op else raw
        finally:
            client.close()

    _check(b"</script>" in request() and request("list") == [])
    trial = request("create", name="版本审核", generations=3, limit=25)
    _check(trial["pending"] == "v3" and trial["active"] == "v2")
    key = trial["id"]
    approved = request(
        "decide",
        key=key,
        revision=trial["revision"],
        action="approve",
        version="v3",
        note="合成验收",
    )
    _check(approved["active"] == "v3" and approved["pending"] is None)
    reverted = request(
        "decide",
        key=key,
        revision=approved["revision"],
        action="rollback",
        version="v1",
        note="演示回滚",
    )
    _check(reverted["active"] == "v1" and reverted["history"][-1]["action"] == "rollback")
    _check(request("view", key=key)["active"] == "v1")
    exported = request("report", key=key)["html"]
    _check("合成验收" not in exported and server.secret not in exported)
    data = json.loads(exported.split('id="report">', 1)[1].split("</script>", 1)[0])
    _check(data["series"]["active_version"] == "v2")
    _check(data["generations"][-1]["decision"]["status"] == "awaiting_human_approval")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    archive = parser.parse_args().app.resolve(strict=True)
    _check(sys.flags.isolated and sys.flags.no_site and archive.is_file())
    sys.path.insert(0, str(archive))
    import outerloop
    from outerloop.workbench import Workspace
    from outerloop.workbench_http import WorkbenchServer

    _check(Path(outerloop.__file__).is_relative_to(archive))
    with tempfile.TemporaryDirectory(prefix="ol app ") as directory:
        try:
            with WorkbenchServer(Workspace(Path(directory))) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    _exercise(server)
                finally:
                    server.shutdown()
                    thread.join()
        finally:
            for base, _, filenames in os.walk(directory):
                for path in [Path(base), *(Path(base) / f for f in filenames)]:
                    if not path.is_symlink():
                        path.chmod(path.stat().st_mode | stat.S_IWUSR)
    print("Portable HTTP create, approve, rollback and original report replay PASS")


if __name__ == "__main__":
    main()
