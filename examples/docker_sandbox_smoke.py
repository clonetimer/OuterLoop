"""Real Docker isolation smoke test; expects OUTERLOOP_TEST_IMAGE pinned by digest."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from outerloop import EvidenceSnapshot, run_docker_sandbox


def main() -> None:
    image = os.environ["OUTERLOOP_TEST_IMAGE"]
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
        script = (
            "set -eu; "
            'test "$(id -u)" = "65534"; '
            'test "$NVIDIA_VISIBLE_DEVICES" = "void"; '
            'test -z "$CUDA_VISIBLE_DEVICES"; '
            "test -f /evidence/trace.txt; "
            "if echo changed > /evidence/trace.txt 2>/dev/null; then exit 41; fi; "
            "if touch /etc/outerloop-write-test 2>/dev/null; then exit 42; fi; "
            "test ! -e /dev/nvidia0; "
            "grep -q '^CapEff:[[:space:]]*0000000000000000$' /proc/self/status; "
            "command -v wget >/dev/null 2>&1; "
            "if wget -T 2 -O /dev/null https://example.com >/dev/null 2>&1; then exit 43; fi; "
            "echo sandbox-ok > /output/result.txt"
        )
        result = run_docker_sandbox(
            image=image,
            command=["sh", "-c", script],
            evidence_dir=root / "evidence",
            output_dir=root / "output",
            timeout_seconds=30,
            cpus=1,
            memory="128m",
            pids_limit=32,
        )
        if result.timed_out or result.exit_code != 0:
            raise RuntimeError(f"Docker isolation smoke failed: {result!r}")
        if (root / "output/result.txt").read_text().strip() != "sandbox-ok":
            raise RuntimeError("sandbox could not write to its designated output mount")
        print("Docker no-network/read-only/non-root/no-capabilities smoke PASS")


if __name__ == "__main__":
    main()
