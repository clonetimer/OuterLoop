import pytest

from outerloop.docker_sandbox import _validate_env, _validate_image, run_docker_sandbox


def test_docker_sandbox_requires_digest_pinned_image():
    _validate_image("busybox@sha256:" + "a" * 64)
    _validate_image("sha256:" + "b" * 64)
    with pytest.raises(ValueError, match="immutable sha256 digest"):
        _validate_image("busybox:latest")


def test_docker_sandbox_environment_is_allow_listed_and_secret_free():
    _validate_env({"OUTERLOOP_TASK_ID": "task-1", "REMOTE_PROXY": "http://127.0.0.1:8765"})
    with pytest.raises(ValueError, match="credentials"):
        _validate_env({"OUTERLOOP_API_KEY": "do-not-pass"})
    with pytest.raises(ValueError, match="not allow-listed"):
        _validate_env({"PATH": "/usr/bin"})


def test_docker_sandbox_rejects_invalid_configuration_before_launch():
    with pytest.raises(ValueError, match="immutable sha256 digest"):
        run_docker_sandbox(
            image="busybox:latest",
            command=["sh", "-c", "true"],
            evidence_dir="unused",
            output_dir="unused-output",
        )
