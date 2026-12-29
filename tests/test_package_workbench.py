"""Build portable zipapps from a local wheel fixture without installing optional packages."""

import base64
import hashlib
import io
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/package_workbench.py"
WHEEL = "outerloop-0.1.0.dev1-py3-none-any.whl"
INFO = "outerloop-0.1.0.dev1.dist-info"
RESOURCES = {
    "workbench.html",
    "series_report.html",
    "evaluation_report.html",
    "lesson_policy.json",
    "lesson_policy_v2.json",
}


def _wheel(path, *, missing="", damaged="", dependency=False):
    # The package builder must consume wheel contents only, without consulting this checkout.
    entries = {f"outerloop/{p.name}": p.read_bytes() for p in (ROOT / "outerloop").glob("*.py")}
    entries.update(
        {
            "outerloop/workbench.html": b"<title>from the wheel</title>",
            "outerloop/series_report.html": b"<h1>Series</h1>",
            "outerloop/lesson_policy.json": b'{"schema_version":1}',
            "outerloop/evaluation_report.html": b"<h1>Offline</h1>",
            "outerloop/lesson_policy_v2.json": b'{"schema_version":1}',
            "outerloop/private_draft.py": b"raise Exception('not a dependency')",
            "outerloop/private.json": b"operator-only",
            "outerloop/.venv/lib/site-packages/unrelated.py": b"not part of package",
            "outerloop/__pycache__/cli.pyc": b"stale",
            f"{INFO}/METADATA": b"Metadata-Version: 2.1\nName: outerloop\nVersion: 0.1.0.dev1\n",
            f"{INFO}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
    )
    if dependency:
        entries[f"{INFO}/METADATA"] += b"Requires-Dist: external-package\n"
    if missing:
        del entries[missing]
    rows = []
    for name, data in entries.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        rows.append(f"{name},sha256={digest},{len(data)}\n")
    rows.append(f"{INFO}/RECORD,,\n")
    entries[f"{INFO}/RECORD"] = "".join(rows).encode()
    if damaged:
        entries[damaged] = b"changed"
    with zipfile.ZipFile(path, "w") as wheel:
        for name, data in entries.items():
            wheel.writestr(name, data)


def _build(path, out, *, ok=True):
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), "--wheel", str(path), "--output", str(out)],
        cwd=out.parent.parent,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == (0 if ok else 3), result.stderr
    assert b"Traceback" not in result.stderr
    return result


@pytest.fixture
def portable(tmp_path):
    source = tmp_path / "dist"
    source.mkdir()
    _wheel(source / WHEEL)
    dest = tmp_path / "发布 包" / "OuterLoop.zip"
    _build(source, dest)
    return dest


def test_portable_reproducible_isolated_package(portable, tmp_path):
    other = tmp_path / "another" / "test.zip"
    _build(tmp_path / "dist" / WHEEL, other)
    assert portable.read_bytes() == other.read_bytes()
    data = portable.read_bytes()
    _build(tmp_path / "dist", portable, ok=False)
    assert portable.read_bytes() == data
    with zipfile.ZipFile(portable) as archive:
        assert set(archive.namelist()) == {"OuterLoop.pyz", "start.cmd", "start.sh", "README.txt"}
        assert archive.getinfo("start.sh").external_attr >> 16 & stat.S_IXUSR
        assert b"\r\n" in archive.read("start.cmd")
        assert b"%~dp0" in archive.read("start.cmd") and b"%*" in archive.read("start.cmd")
        assert "3.10" in archive.read("README.txt").decode("utf-8")
        with zipfile.ZipFile(io.BytesIO(archive.read("OuterLoop.pyz"))) as app:
            assert app.read("outerloop/workbench.html") == b"<title>from the wheel</title>"
            assert all(f"outerloop/{name}" in app.namelist() for name in RESOURCES)
            assert "outerloop/workbench_http.py" in app.namelist()
            assert not any(
                s in name
                for name in app.namelist()
                for s in ("private", "__pycache__", ".venv", "dist-info", "tests")
            )


def test_pyz_and_launcher_run_in_isolation_from_another_directory(portable, tmp_path):
    app = portable.parent
    with zipfile.ZipFile(portable) as archive:
        archive.extractall(app)
    # User directory and cwd can contain unrelated packages with identical import names.
    (tmp_path / "outerloop.py").write_text("raise RuntimeError('wrong import')")
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    commands = [[sys.executable, "-I", "-S", "-X", "utf8", str(app / "OuterLoop.pyz")]]
    if os.name == "posix":
        commands.append(["/bin/sh", str(app / "start.sh")])
    else:
        commands.append([str(app / "start.cmd")])
    for command in commands:
        result = subprocess.run(
            [*command, "--help"],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            timeout=20,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert all(
            arg in result.stdout
            for arg in (b"--workspace", b"--attach", b"--no-browser", b"--port")
        )
    if os.name == "posix":
        no_python = subprocess.run(
            commands[-1],
            env={"PATH": str(tmp_path)},
            cwd=tmp_path,
            capture_output=True,
            timeout=20,
            check=False,
        )
        assert no_python.returncode != 0 and b"Python 3.10" in no_python.stderr


@pytest.mark.parametrize(
    "problem", ["missing", "damaged", "module", "multiple", "dependency", "empty"]
)
def test_invalid_wheel_never_publishes_partial_package(tmp_path, problem):
    destination = tmp_path / "stage" / "output.zip"
    if problem != "empty":
        _wheel(
            tmp_path / WHEEL,
            missing={"missing": "outerloop/workbench.html", "module": "outerloop/workbench.py"}.get(
                problem, ""
            ),
            damaged="outerloop/cli.py" if problem == "damaged" else "",
            dependency=problem == "dependency",
        )
    if problem == "multiple":
        (tmp_path / WHEEL.replace("dev1", "dev2")).write_bytes(b"another build")
    _build(tmp_path, destination, ok=False)
    assert not destination.exists()
