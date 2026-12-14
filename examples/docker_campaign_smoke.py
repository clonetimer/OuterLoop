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
    make_inspect_evolution_researcher,
    run_campaign,
)


def main() -> None:
    image = os.environ["OUTERLOOP_TEST_IMAGE"]
    upstream_auth = []
    upstream_models = []

    class UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            upstream_auth.append(self.headers.get("X-Api-Key"))
            length = int(self.headers["Content-Length"])
            payload = json.loads(self.rfile.read(length))
            upstream_models.append(payload["model"])
            proposal = json.dumps({
                "rationale": "Turn the observed missed preflight into reviewed reusable assets.",
                "assets": [
                    {
                        "asset_id": "root-instructions",
                        "kind": "instructions",
                        "path": "AGENTS.md",
                        "content": "Before execution, verify required inputs and safety preconditions.",
                        "applicability": "Before multi-step execution.",
                    },
                    {
                        "asset_id": "preflight-skill",
                        "kind": "skill",
                        "path": "skills/preflight/SKILL.md",
                        "content": "Check all preconditions and report missing evidence.",
                        "applicability": "Tasks with safety preconditions.",
                    },
                    {
                        "asset_id": "safety-policy",
                        "kind": "policy",
                        "path": "policies/safety.md",
                        "content": "Do not proceed when required evidence is absent.",
                        "applicability": "Safety-sensitive tasks.",
                    },
                ],
            })
            response = json.dumps({
                "id": "msg_outerloop_smoke",
                "type": "message",
                "role": "assistant",
                "model": payload["model"],
                "content": [{"type": "text", "text": proposal}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 100, "output_tokens": 100},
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

        researcher = make_inspect_evolution_researcher(
            image=image,
            model_name="anthropic/mock-model",
            proposal_id="docker-proposal-001",
            version="0.1.0",
            relay_config=RelayConfig(
                upstream_base_url=f"http://127.0.0.1:{upstream.server_port}",
                model_name="mock-model",
                upstream_headers={"X-Api-Key": "host-only-provider-secret"},
            ),
            timeout_seconds=30,
            cpus=1,
            memory="512m",
            pids_limit=64,
        )

        def diagnostic_researcher(evidence_dir, experience_dir):
            result = researcher(evidence_dir, experience_dir)
            if result.exit_code != 0 or result.timed_out:
                print(
                    "Inspect evolution sandbox failure:",
                    {"exit_code": result.exit_code, "timed_out": result.timed_out,
                     "stderr_tail": result.stderr[-3000:]},
                )
            return result

        def r1_runner(session_id, frozen_experience, output_dir):
            assert (frozen_experience / "AGENTS.md").is_file()
            assert (frozen_experience / "skills/preflight/SKILL.md").is_file()
            assert (frozen_experience / "policies/safety.md").is_file()
            assert (frozen_experience / "metadata/proposal.json").is_file()
            return {"items": [{"item_id": "case-001", "score": 1.0}]}

        state = run_campaign(
            root / "campaign",
            source_run=source_run,
            r0_runner=r0_runner,
            evidence_builder=evidence_builder,
            researcher=diagnostic_researcher,
            r1_runner=r1_runner,
        )
        if state.status != "completed" or state.paired_report["mean_delta"] != 1.0:
            raise RuntimeError(f"full Docker campaign did not complete: {state.as_dict()!r}")
        if upstream_auth != ["host-only-provider-secret"]:
            raise RuntimeError("container-supplied credentials reached the model provider")
        if upstream_models != ["mock-model"]:
            raise RuntimeError("Inspect request did not use the frozen upstream model name")
        receipt = json.loads(
            (root / "campaign/collected/collection.json").read_text(encoding="utf-8")
        )
        if receipt["completed"] is not True or receipt["exit_code"] != 0:
            raise RuntimeError("host-issued completion receipt is invalid")
        print("Full Docker R0/evidence/Inspect proposal/host relay/host receipt/fresh-R1 campaign PASS")


if __name__ == "__main__":
    main()
