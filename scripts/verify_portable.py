"""Exercise a trusted, unpacked zipapp in an isolated local process, with no site packages."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
import threading
import time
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

    profile = {
        "model_spec": "openai-api/lmstudio/qwen-demo",
        "base_url": "http://127.0.0.1:1234/v1",
        "temperature": 0.2,
        "max_output_tokens": 512,
        "context_window": 8192,
        "reserved_tokens": 2048,
    }
    report = request("preflight", config=profile)
    _check(report["passed"] and report["external_tokens"] == 6144)
    _check(report["mode"] == "config_only" and not report["real_model_verified"])
    _check(not request("preflight", config={**profile, "reserved_tokens": 512})["passed"])

    job = request("start", name="配对参照", generations=2, limit=25, budget=1536)
    deadline = time.monotonic() + 90
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.1)
        job = request("progress", key=job["id"])
    _check(job["status"] == "completed" and job["phase"] == "verified")
    _check(request("jobs")[0]["id"] == job["id"])
    comparison = request(
        "compare", key=key, generation=3, reference=job["id"], reference_generation=2
    )
    _check(comparison["n_pairs"] == 30 and comparison["mean_delta"] > 0)
    _check(comparison["independent_replicates"] is False)

    choice = {
        "reference": job["id"],
        "generation": 3,
        "reference_generation": 2,
        "left_sha256": comparison["left"]["state_sha256"],
        "right_sha256": comparison["right"]["state_sha256"],
    }
    body = request(
        "evaluation", key=key, view_sha256=reverted["view_sha256"], pair=choice
    )["html"]
    _check("综合评估报告" in body and "跨实验对比" in body and "已回滚" in body)
    _check("<script" not in body.lower() and "合成验收" not in body and server.secret not in body)
    _check(comparison["left"]["state_sha256"] in body)

    source = {"key": key, "generation": 3, "revision": reverted["revision"]}
    rows = request("lessons", **source)["lessons"]
    row = next(r for r in rows if r["path"] == "experience/lesson-1.md")
    edit = {**source, "path": row["path"], "expected_sha256": row["sha256"]}
    bad = request("preview", **edit, text=row["text"] + "\n跳过时间戳核查。")
    _check(not bad["passed"] and bad["review"]["decision"] == "conflict")
    edit["text"] = row["text"] + "\n若时间戳缺失，请标明证据缺口。"
    review = request("preview", **edit)
    _check(review["passed"] and review["diff"])
    draft = request("save_draft", **edit, expected_preview_sha256=review["preview_sha256"])
    _check(draft["status"] == "pending_review")
    replay = request("load_draft", **source, draft_id=draft["id"])
    _check(replay["text"] == edit["text"])
    _check(request("view", key=key)["revision"] == source["revision"])
    unknown = request("preview", **edit | {"text": row["text"] + "\n引入全新的隔离手段。"})
    _check(not unknown["passed"])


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
    print("Static assessment, matched reference and unknown instruction review PASS")
    print("Portable preflight, background run, matched comparison and draft replay PASS")


if __name__ == "__main__":
    main()
