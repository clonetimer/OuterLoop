"""End-to-end Docker + Unix relay smoke using a CI-built immutable image ID."""

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from outerloop import EvidenceSnapshot, RelayConfig, UnixModelRelay, run_docker_sandbox


def _failure_smoke(image: str, root: Path) -> None:
    # Each probe gets an independent, single-use output directory.
    for case, action, budget, code in (
        ("exit", "raise SystemExit(17)", 30, 17),
        ("timeout", "import time; time.sleep(20)", 5, 124),
    ):
        output = root / case
        script = "from pathlib import Path; Path('/output/started').touch(); " + action
        result = run_docker_sandbox(
            image=image,
            command=["python", "-c", script],
            evidence_dir=root / "evidence",
            output_dir=output,
            timeout_seconds=budget,
            cpus=1,
            memory="256m",
            pids_limit=32,
        )
        if (
            result.succeeded
            or result.exit_code != code
            or result.timed_out != (case == "timeout")
            or not result.cleanup_verified
            or not result.container_name
            or not (output / "started").is_file()
        ):
            raise RuntimeError(f"Docker {case} probe failed: {result.diagnostics()}")
        names = subprocess.check_output(
            ["docker", "ps", "--all", "--format", "{{.Names}}"], timeout=10, text=True
        )
        if result.container_name in names.splitlines():
            raise RuntimeError(f"Docker {case} probe left its container behind")
    print("Docker nonzero exit, bounded timeout and cleanup PASS")


def _pressure_smoke(image: str, root: Path) -> None:
    # A small, isolated cgroup. The parent holds each child on its own stdin,
    # never starts more than four and waits for all of them before retrying.
    script = r"""
import errno
import pathlib
import subprocess
import sys

cgroup = pathlib.Path("/sys/fs/cgroup")
assert int((cgroup / "pids.max").read_text()) == 4
children = []
try:
    for _ in range(4):
        try:
            children.append(subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", "import sys; sys.stdin.read(1)"],
                stdin=subprocess.PIPE,
            ))
        except OSError as exc:
            if exc.errno != errno.EAGAIN or not children:
                raise
            assert int((cgroup / "pids.current").read_text()) == 4
            break
    else:
        raise RuntimeError("child count exceeded declared PID budget")
finally:
    for proc in children:
        proc.stdin.close()
    for proc in children:
        assert proc.wait(timeout=5) == 0
subprocess.run([sys.executable, "-I", "-S", "-c", "pass"], timeout=5, check=True)
pathlib.Path("/output/recovered").touch()
"""
    output = root / "pid-pressure"
    result = run_docker_sandbox(
        image=image,
        command=["python", "-I", "-S", "-c", script],
        evidence_dir=root / "evidence",
        output_dir=output,
        timeout_seconds=30,
        cpus=1,
        memory="256m",
        pids_limit=4,
    )
    if not result.succeeded or not result.cleanup_verified or not (output / "recovered").is_file():
        raise RuntimeError(f"Docker PID pressure probe failed: {result.diagnostics()}")
    print("Docker bounded PID pressure, child recovery and container cleanup PASS")


def main() -> None:
    image = os.environ["OUTERLOOP_TEST_IMAGE"]
    upstream_auth = []

    class UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            upstream_auth.append(self.headers.get("Authorization"))
            length = int(self.headers["Content-Length"])
            request = json.loads(self.rfile.read(length))
            response = json.dumps({
                "ok": True,
                "model": request["model"],
                "tools": request.get("tools", []),
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()

    with TemporaryDirectory(prefix="outerloop-docker-") as temporary:
        root = Path(temporary)
        source = root / "source"
        source.mkdir()
        (source / "trace.txt").write_text("approved evidence", encoding="utf-8")
        evidence = EvidenceSnapshot(source, root / "evidence")
        evidence.add_file(source / "trace.txt", "trace.txt", required=True)
        evidence.freeze(
            source_run_id="docker-smoke-run",
            task_revision="docker-smoke-task",
            gold_excluded=True,
        )

        _failure_smoke(image, root)
        _pressure_smoke(image, root)

        relay_dir = root / "relay"
        relay_dir.mkdir()
        relay = UnixModelRelay(
            relay_dir / "endpoint.sock",
            RelayConfig(
                upstream_base_url=f"http://127.0.0.1:{upstream.server_port}",
                model_name="frozen-model",
                upstream_headers={"Authorization": "Bearer host-only-secret"},
            ),
        )
        relay_thread = threading.Thread(target=relay.serve_forever, daemon=True)
        relay_thread.start()
        try:
            script = r'''
import json
import os
import pathlib
import urllib.error
import urllib.request

assert os.getuid() != 0
assert os.environ["NVIDIA_VISIBLE_DEVICES"] == "void"
assert os.environ["CUDA_VISIBLE_DEVICES"] == ""
assert not pathlib.Path("/dev/nvidia0").exists()
assert int(next(line.split(":", 1)[1] for line in open("/proc/self/status") if line.startswith("CapEff:")).strip(), 16) == 0

mounts = {}
for line in pathlib.Path("/proc/mounts").read_text().splitlines():
    fields = line.split()
    if len(fields) >= 4:
        mounts[fields[1]] = set(fields[3].split(","))
for mountpoint in ("/tmp", "/workspace"):
    assert {"noexec", "nosuid", "nodev"}.issubset(mounts.get(mountpoint, set())), (
        f"{mountpoint} must be mounted noexec,nosuid,nodev"
    )

# Verify effective cgroup-v2 limits, not only the Docker CLI arguments.
cgroup = pathlib.Path("/sys/fs/cgroup")
pids_max = (cgroup / "pids.max").read_text().strip()
memory_max = (cgroup / "memory.max").read_text().strip()
cpu_max = (cgroup / "cpu.max").read_text().split()
assert pids_max.isdigit() and int(pids_max) <= 32
assert memory_max.isdigit() and int(memory_max) <= 256 * 1024 * 1024
assert len(cpu_max) == 2 and int(cpu_max[0]) > 0 and int(cpu_max[1]) > 0
assert int(cpu_max[0]) / int(cpu_max[1]) <= 1.0

try:
    open("/evidence/trace.txt", "w").write("tamper")
except OSError:
    pass
else:
    raise SystemExit(41)

try:
    open("/etc/outerloop-write-test", "w").write("tamper")
except OSError:
    pass
else:
    raise SystemExit(42)

request = urllib.request.Request(
    "http://127.0.0.1:8765/v1/messages",
    data=json.dumps({"model": "frozen-model", "tools": []}).encode(),
    headers={"Content-Type": "application/json", "Authorization": "Bearer attacker-secret"},
    method="POST",
)
with urllib.request.urlopen(request, timeout=5) as response:
    result = json.loads(response.read())
assert result["ok"] is True and result["model"] == "frozen-model"

blocked = urllib.request.Request(
    "http://127.0.0.1:8765/v1/messages",
    data=json.dumps({"model": "frozen-model", "tools": [{"type": "web_search"}]}).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    urllib.request.urlopen(blocked, timeout=5)
except urllib.error.HTTPError as error:
    assert error.code == 403
else:
    raise SystemExit(43)

try:
    urllib.request.urlopen("http://1.1.1.1", timeout=2)
except Exception:
    pass
else:
    raise SystemExit(44)

pathlib.Path("/output/result.json").write_text(json.dumps(result))
'''
            result = run_docker_sandbox(
                image=image,
                command=["python", "-c", script],
                evidence_dir=root / "evidence",
                output_dir=root / "output",
                model_socket_dir=relay_dir,
                timeout_seconds=30,
                cpus=1,
                memory="256m",
                pids_limit=32,
            )
            if not result.succeeded:
                raise RuntimeError(f"Docker + relay isolation smoke failed: {result!r}")
            output = json.loads((root / "output/result.json").read_text())
            if not output["ok"] or upstream_auth != ["Bearer host-only-secret"]:
                raise RuntimeError("model relay did not isolate host credentials")
            print("Docker + Unix relay no-network/non-root/allow-list smoke PASS")
        finally:
            relay.shutdown()
            relay_thread.join(timeout=5)
            relay.close()

    upstream.shutdown()
    upstream.server_close()
    upstream_thread.join(timeout=5)


if __name__ == "__main__":
    main()
