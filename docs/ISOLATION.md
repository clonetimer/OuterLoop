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

The CI Docker smoke test pulls BusyBox, resolves its immutable repository digest, and verifies the container runs as non-root, cannot modify evidence, has no effective capabilities or NVIDIA device, cannot reach the public network, and can write only to the designated output mount.

Production acceptance still requires:
1. a reviewed, digest-pinned evolution image and software bill of materials;
2. adversarial container escape and resource-exhaustion tests;
3. a live host-side model relay with request/path/model/tool allow-lists;
4. an actual untrusted evolution task running end-to-end through the relay;
5. audit of output collection and secret-free logs.
