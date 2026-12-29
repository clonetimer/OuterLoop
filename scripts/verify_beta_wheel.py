"""Run a trusted OuterLoop wheel in a fresh, offline, base-only Python environment."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

RESOURCES = (
    "__init__.py",
    "cli.py",
    "offline_history.py",
    "lesson_policy.json",
    "series_report.html",
    "evaluation_report.html",
    "evaluation_report.py",
    "workbench_flow.py",
    "lesson_policy_v2.json",
    "workbench.py",
    "workbench_http.py",
    "workbench.html",
)


def _require(condition):
    if not condition:
        raise ValueError("acceptance check failed")


def _wheel(path: Path) -> Path:
    if path.is_dir():
        candidates = list(path.glob("outerloop-*.whl"))
        _require(len(candidates) == 1)
        path = candidates[0]
    _require(path.is_file() and path.match("outerloop-*.whl"))
    return path.resolve()


def _run(cwd: Path, *args, expected=0) -> bytes:
    # In particular, keep the caller's editable install, API keys and pip options out.
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "COMSPEC",
            "PATHEXT",
            "SYSTEMDRIVE",
            "WINDIR",
            "LD_LIBRARY_PATH",
            "DYLD_LIBRARY_PATH",
        }
    }
    env.update(
        TEMP=str(cwd),
        TMP=str(cwd),
        TMPDIR=str(cwd),
        HOME=str(cwd),
        USERPROFILE=str(cwd),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        PIP_CONFIG_FILE=os.devnull,
    )
    result = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        check=False,
        timeout=240,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != expected:
        raise subprocess.CalledProcessError(result.returncode, args)
    return result.stdout


def _load(path: Path):
    return json.loads(path.read_bytes())


def _install(record: dict, root: Path, original: Path) -> tuple[Path, Path, Path]:
    checkout = Path(__file__).resolve().parents[1]
    if (checkout / "outerloop").is_dir():
        _require(not root.is_relative_to(checkout))
    wheel = root / original.name
    shutil.copyfile(original, wheel)
    record["wheel_sha256"] = hashlib.sha256(wheel.read_bytes()).hexdigest()

    record["step"] = "package_resources"
    with zipfile.ZipFile(wheel) as archive:
        resources = {}
        for name in RESOURCES:
            entry = "outerloop/" + name
            _require(archive.namelist().count(entry) == 1)
            resources[name] = archive.read(entry)
            _require(resources[name])

    page = resources["workbench.html"].decode("utf-8").lower()
    _, opening, script = page.partition("<script>")
    code, closing, _ = script.partition("</script>")
    _require(opening and closing and "/api" in code and "x-outerloop" in code)

    record["step"] = "venv"
    venv = root / "empty env"
    _run(root, sys.executable, "-I", "-m", "venv", venv)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    cli = scripts / ("outerloop.exe" if os.name == "nt" else "outerloop")
    record["step"] = "install"
    _run(
        root,
        python,
        "-I",
        "-m",
        "pip",
        "--isolated",
        "--disable-pip-version-check",
        "install",
        "--no-index",
        "--no-deps",
        "--no-cache-dir",
        "--no-input",
        wheel,
    )
    record["step"] = "installed_package"
    probe = (
        "import json, sys, outerloop; "
        "print(json.dumps([sys.prefix, sys.base_prefix, outerloop.__file__]))"
    )
    prefix, base, location = json.loads(_run(root, python, "-I", "-c", probe))
    installed = Path(location).resolve().parent
    _require(Path(prefix).resolve() == venv and Path(base).resolve() != venv)
    _require(installed.is_relative_to(venv))
    _require(all((installed / name).read_bytes() == body for name, body in resources.items()))
    record["step"] = "console_script"
    help_text = _run(root, cli, "--help")
    _require(
        all(
            name in help_text
            for name in (
                b"series-trends", b"experience-compose", b"workbench",
                b"experiment-compare", b"experiment-replicate", b"provider-preflight",
            )
        )
    )

    return python, cli, installed


def _exercise(record: dict, root: Path, original: Path) -> None:
    python, cli, installed = _install(record, root, original)
    record["step"] = "synthetic_series"
    demo = root / "six generations"
    invocation = "from outerloop.offline_history import main; raise SystemExit(main())"
    run_demo = (python, "-I", "-c", invocation, "--output", demo)
    _run(root, *run_demo)
    state = demo / "series/series-state.json"
    registry = demo / "synthetic-registry"
    _require(_load(registry / "active.json")["version"] == "v5")
    _require((registry / "versions/v6/content-manifest.json").is_file())
    _require(_load(state)["stopped_reason"] == "generation_6_historical_gate_rejected")
    history = (registry / "activation-history.jsonl").read_bytes().splitlines()
    _require([json.loads(row)["version"] for row in history] == [f"v{i}" for i in range(1, 6)])

    record["step"] = "series_replay"
    roots = [demo / f"series/generation-{i:03}" for i in range(1, 7)]
    report, html = root / "series report.json", root / "series report.html"
    trends = (cli, "series-trends", "--campaigns", *roots, "--series-state", state)
    _run(root, *trends, "--output", report, "--html", html)
    data = _load(report)
    _require(data["n_generations"] == 6 and data["n_pairs"] == 30)
    _require(data["provenance"]["model_spec"] == "mockllm/outerloop-demo")
    _require(data["series"]["state_sha256"] == hashlib.sha256(state.read_bytes()).hexdigest())
    _require(data["series"]["active_version"] == "v5")
    last = data["generations"][-1]
    _require(last["version"] == "v6" and last["decision"]["status"] == "rejected")
    _require(last["decision"]["historical_reasons"] == ["historical_critical_regression"])
    _require(last["r1_mean"] > data["generations"][-2]["r1_mean"])
    record.update(generations=6, pairs_per_generation=30, active_version="v5", rejected="v6")

    record["step"] = "embedded_report"
    body = html.read_text(encoding="utf-8")
    embedded = body.split('<script type="application/json" id="report">', 1)[1].split(
        "</script>", 1
    )
    _require(len(embedded) == 2 and json.loads(embedded[0]) == data)
    _require("synthetic-fixture-only" not in body and "synthetic-registry" not in body)

    record["step"] = "readonly_workbench"
    mount = """
import json
import sys
from pathlib import Path
from outerloop.workbench import Workspace

workspace = Workspace(Path(sys.argv[1]), [Path(sys.argv[2])])
run = workspace.view(workspace.list()[0]["id"])
print(json.dumps([run["readonly"], run["pending"], run["rollback"], run["trend"]]))
"""
    attached = _run(root, python, "-I", "-c", mount, root / "empty workspace", state.parent)
    _require(json.loads(attached) == [True, None, [], data])

    record["step"] = "lesson_review"
    policy, review = installed / "lesson_policy_v2.json", root / "lesson review.json"
    _run(root, cli, "lesson-review", "--campaigns", *roots, "--policy", policy, "--output", review)
    checked = _load(review)
    _require(checked["passed"] is True and checked["decision"] == "no_listed_conflict")
    _require(checked["policy_sha256"] == hashlib.sha256(policy.read_bytes()).hexdigest())
    _require(
        [r["tree_sha256"] for r in checked["generations"]]
        == [r["tree_sha256"] for r in data["generations"]]
    )
    _require(len(checked["generations"][-1]["matched_rule_ids"]) == 6)
    for campaign, reviewed in zip(roots, checked["generations"], strict=True):
        _require(_load(campaign / "campaign-state.json")["frozen"]["lesson_review"] == reviewed)

    record["step"] = "compose"
    draft = root / "reviewed input"
    compose = (
        cli,
        "experience-compose",
        "--campaigns",
        *roots[:3],
        "--max-context-bytes",
        "1536",
        "--output",
        draft,
    )
    _run(root, *compose)
    plan = draft / "plan.json"
    _require(_load(plan) == _load(demo / "compositions/for-v4/plan.json"))
    duplicate, kept = "experience/repeated.md", "experience/lesson-2.md"
    _require(_load(plan)["omitted"] == [{"reason": "duplicate", "path": duplicate, "kept": kept}])
    _require((roots[2] / "frozen_experience" / duplicate).is_file())
    _require((draft / "current_content" / kept).is_file())
    _require(not (draft / "current_content" / duplicate).exists())

    record["step"] = "no_overwrite"
    protected = {path: path.read_bytes() for path in (state, plan, report, html)}
    fresh_report = root / "refused.json"
    _run(root, *run_demo, expected=3)
    _run(root, *compose, expected=3)
    _run(root, *trends, "--output", fresh_report, "--html", html, expected=3)
    _require(not fresh_report.exists())
    _require(all(path.read_bytes() == before for path, before in protected.items()))
    _require(hashlib.sha256(state.read_bytes()).hexdigest() == data["series"]["state_sha256"])
    record.update(
        checks=[
            "isolated_install",
            "packaged_resources",
            "console_script",
            "synthetic_series",
            "series_replay",
            "embedded_report",
            "readonly_workbench",
            "lesson_review",
            "compose",
            "no_overwrite",
        ]
    )
    record["step"] = "cleanup"


def verify(source: Path) -> dict:
    record = {
        "schema_version": 1,
        "scope": "offline_synthetic_wheel",
        "platform": sys.platform,
        "python": ".".join(map(str, sys.version_info[:3])),
        "step": "wheel",
    }
    try:
        wheel = _wheel(source)
        with tempfile.TemporaryDirectory(prefix="ol beta ") as directory:
            root = Path(directory).resolve()
            try:
                _exercise(record, root, wheel)
            finally:
                # Clear read-only flags only on the disposable synthetic tree. In
                # particular, do not chmod any interpreter symlinks in the venv.
                for folder, _, files in os.walk(root / "six generations"):
                    for item in [Path(folder), *(Path(folder) / f for f in files)]:
                        if not item.is_symlink():
                            item.chmod(item.stat().st_mode | stat.S_IWUSR)
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        RuntimeError,
    ) as exc:
        # Child output and exception messages can include private paths. Keep only fixed fields.
        record.update(result="failed", failed_step=record.pop("step"), error=type(exc).__name__)
        if isinstance(exc, subprocess.CalledProcessError):
            record["exit_code"] = exc.returncode
    else:
        record.pop("step")
        record.update(result="passed")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True, help="wheel or single-wheel directory")
    parser.add_argument("--output", type=Path, help="new JSON acceptance record")
    args = parser.parse_args()
    try:
        if args.output is not None and (args.output.exists() or args.output.is_symlink()):
            raise FileExistsError
        record = verify(args.wheel)
        if args.output is not None:
            with args.output.open("x", encoding="utf-8", newline="\n") as out:
                out.write(json.dumps(record, sort_keys=True) + "\n")
    except OSError as exc:
        record = {"result": "failed", "failed_step": "output", "error": type(exc).__name__}
    print(json.dumps(record, sort_keys=True))
    return 0 if record["result"] == "passed" else 3


if __name__ == "__main__":
    raise SystemExit(main())
