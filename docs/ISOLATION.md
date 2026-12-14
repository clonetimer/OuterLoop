# Docker isolation runtime

run_docker_sandbox() launches one process in Docker and refuses mutable image tags. The image must be addressed by sha256 digest.

Enforced container settings:
- network mode none;
- no GPU devices passed through, with NVIDIA_VISIBLE_DEVICES=void and CUDA_VISIBLE_DEVICES empty;
- read-only root filesystem;
- non-root UID/GID 65534:65534;
- all Linux capabilities dropped and no-new-privileges enabled;
- private IPC, PID limit, CPU and memory limits;
- evidence mounted read-only after its frozen manifest and hashes are verified;
- a separate writable output mount;
- bounded tmpfs for temporary files and workspace;
- no host environment inheritance and no credential variables passed into the container;
- timeout and forced container cleanup, with no automatic retry.

An optional model relay directory may be mounted read-only only when it contains exactly one Unix socket named endpoint.sock. The host-side model relay server is not implemented yet; do not treat this socket option as a working provider connection.

The CI Docker smoke builds the OuterLoop evolution image from a Python base resolved to an immutable digest. It verifies non-root execution, evidence and root-filesystem write protection, zero effective capabilities, no NVIDIA device, no public network access, writable output isolation, and a complete model request through the mounted Unix socket. The full campaign smoke additionally runs Inspect's Anthropic provider inside the container using a non-secret placeholder key; the host relay strips that key, injects its host-only provider credential, and forwards to a deterministic local Anthropic-compatible mock endpoint. Inspect then generates a candidate package which is validated, host-sealed, frozen, and followed by a fresh R1 run. The host relay injects its provider credential; the container's attacker-supplied Authorization header is not forwarded. The relay socket is owner/group-only (0660) and its mount directory is group-traversable only (0750); the container runs as the host's non-root UID (or UID 65534 when the host process is root) with the host output directory's group ID. This lets the host safely collect and clean the container-owned output while preserving non-root execution. The output mount is owner/group writable (0770), not world-writable. A hosted web-search tool request is rejected before reaching the upstream.

Production acceptance still requires:
1. a reviewed, digest-pinned evolution image and software bill of materials;
2. adversarial container escape and resource-exhaustion tests;
3. a live host-side model relay with request/path/model/tool allow-lists;
4. an actual untrusted evolution task running end-to-end through the relay;
5. audit of output collection and secret-free logs.


## Full campaign integration test

The Docker CI job also runs examples/docker_campaign_smoke.py. It uses a real digest-pinned Docker container, the host Unix-socket relay, a local mock upstream model endpoint, the one-shot campaign orchestrator, host-issued completion receipt, and a fresh R1 runner. The smoke verifies the container reads only the frozen evidence, generates an ExperienceSpec-valid package, cannot substitute its own provider credential, and cannot proceed to R1 until the host verifies the sandbox exit and output tree.

This is an integration-contract test using a local deterministic upstream. It does not establish real-provider quality improvement or production-grade container escape resistance.
