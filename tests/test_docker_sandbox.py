import pytest

from outerloop.docker_sandbox import (
    _validate_env,
    _validate_image,
    _validate_limits,
    run_docker_sandbox,
)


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


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout_seconds": 0, "cpus": 1, "memory": "256m", "pids_limit": 32},
        {"timeout_seconds": True, "cpus": 1, "memory": "256m", "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": float("nan"), "memory": "256m", "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": float("inf"), "memory": "256m", "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": 65, "memory": "256m", "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": 1, "memory": "32m", "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": 1, "memory": None, "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": 1, "memory": "512g", "pids_limit": 32},
        {"timeout_seconds": 10, "cpus": 1, "memory": "256m", "pids_limit": 4097},
        {"timeout_seconds": 10, "cpus": 1, "memory": "256m", "pids_limit": True},
    ],
)
def test_sandbox_resource_limits_fail_closed(kwargs):
    with pytest.raises(ValueError):
        _validate_limits(**kwargs)


def test_sandbox_resource_limits_accept_bounded_values():
    _validate_limits(
        timeout_seconds=600,
        cpus=4.0,
        memory="16g",
        pids_limit=128,
    )
    _validate_limits(
        timeout_seconds=30,
        cpus=1,
        memory="256m",
        pids_limit=32,
    )
