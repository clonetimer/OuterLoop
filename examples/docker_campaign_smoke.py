"""End-to-end real Docker campaign: R0 -> evidence -> relay-backed evolution -> host receipt -> fresh R1."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from outerloop import (
    EvidenceSnapshot,
    RelayConfig,
    make_docker_researcher,
    run_campaign,
)


def main() -> None:
    image = os.environ["OUTERLOOP_TEST_IMAGE"]
    upstream_auth = []

    class UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            upstream_auth.append(self.headers.get("Authorization"))
            length = int(self.headers["Content-Length"])
            payload = json.loads(self.rfile.read(length))
            response = json.dumps({
                "id": "relay-smoke",
                "model": payload["model"],
                "content": [{"type": "text", "text": "Candidate instruction generated from evidence."}],
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()

    with TemporaryDirectory(prefix="outerloop-full-campaign-") as temporary:
        root = Path(temporary)
        source_run = root / "source-run"
        source_run.mkdir()
        (source_run / "trace.txt").write_text(
            "The previous agent omitted a preflight validation.", encoding="utf-8"
        )

        def r0_runner(session_id, output_dir):
            return {"items": [{"item_id": "case-001", "score": 0.0}]}

        def evidence_builder(source, destination, r0):
            snapshot = EvidenceSnapshot(source, destination)
            snapshot.add_file(source / "trace.txt", "trace.txt", required=True)
            return snapshot.freeze(
                source_run_id=r0.session_id,
                task_revision="docker-campaign-smoke-v1",
                gold_excluded=True,
            )

        agent_script = r'''
import json
import pathlib
import urllib.request

request = urllib.request.Request(
    "http://127.0.0.1:8765/v1/messages",
    data=json.dumps({"model": "frozen-model", "tools": []}).encode(),
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer container-controlled-value",
    },
    method="POST",
)
with urllib.request.urlopen(request, timeout=5) as response:
    payload = json.loads(response.read())
assert payload["model"] == "frozen-model"
assert "Candidate instruction" in payload["content"][0]["text"]
evidence = pathlib.Path("/evidence/trace.txt").read_text()
assert "preflight validation" in evidence
experience = pathlib.Path("/output/experience")
experience.mkdir()
(experience / "CLAUDE.md").write_text(
    "Before execution, verify required inputs and record missing evidence. "
    "This candidate was generated from the approved evidence snapshot.",
    encoding="utf-8",
)
'''
        researcher = make_docker_researcher(
            image=image,
            command=["python", "-c", agent_script],
            relay_config=RelayConfig(
                upstream_base_url=f"http://127.0.0.1:{upstream.server_port}",
                model_name="frozen-model",
                upstream_headers={"Authorization": "Bearer host-only-provider-secret"},
            ),
            timeout_seconds=30,
            cpus=1,
            memory="256m",
            pids_limit=32,
        )

        def r1_runner(session_id, frozen_experience, output_dir):
            assert (frozen_experience / "CLAUDE.md").is_file()
            return {"items": [{"item_id": "case-001", "score": 1.0}]}

        state = run_campaign(
            root / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=evidence_builder,
            researcher=researcher,
            r1_runner=r1_runner,
        )
        if state.status != "completed" or state.paired_report["mean_delta"] != 1.0:
            raise RuntimeError(f"full Docker campaign did not complete: {state.as_dict()!r}")
        if upstream_auth != ["Bearer host-only-provider-secret"]:
            raise RuntimeError("container-supplied credentials reached the model provider")
        receipt = json.loads(
            (root / "campaign/collected/collection.json").read_text(encoding="utf-8")
        )
        if receipt["completed"] is not True or receipt["exit_code"] != 0:
            raise RuntimeError("host-issued completion receipt is invalid")
        print("Full Docker R0/evidence/evolution/host-receipt/fresh-R1 campaign PASS")


if __name__ == "__main__":
    main()
