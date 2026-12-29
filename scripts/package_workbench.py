"""Bundle a trusted, already-built OuterLoop wheel as an offline workbench zipapp."""

from __future__ import annotations

import argparse
import ast
import base64
import csv
import hashlib
import io
import re
import stat
import sys
import zipfile
from email.parser import BytesParser
from pathlib import Path

_RESOURCES = (
    "workbench.html",
    "series_report.html",
    "evaluation_report.html",
    "lesson_policy.json",
    "lesson_policy_v2.json",
)
_ENTRY = """import sys
if sys.version_info < (3, 10):
    sys.exit("OuterLoop requires Python 3.10 or newer.")
from outerloop.cli import main
sys.argv.insert(1, "workbench")
raise SystemExit(main())
"""

_WINDOWS = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
py -3 -I -S -X utf8 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto runpy
python -I -S -X utf8 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto runpython
echo OuterLoop 需要 Python 3.10 或更高版本。请安装 Python 并将它加入 PATH 后重试。
pause
exit /b 1
:runpy
py -3 -I -S -X utf8 "%~dp0OuterLoop.pyz" %*
goto done
:runpython
python -I -S -X utf8 "%~dp0OuterLoop.pyz" %*
:done
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
"""

_POSIX = """#!/bin/sh
set -eu
for command in python3 python; do
    if "$command" -I -S -X utf8 -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
        exec "$command" -I -S -X utf8 "$(dirname "$0")/OuterLoop.pyz" "$@"
    fi
done
echo 'OuterLoop 需要 Python 3.10 或更高版本。请安装 Python 并将它加入 PATH 后重试。' >&2
exit 1
"""

_README = """OuterLoop R1.2  ·  离线实验工作台

请先完整解压。需要 Python 3.10 或更高版本和本机浏览器，无需安装第三方包。

Windows       双击 start.cmd
Linux/macOS   在解压目录打开终端并运行 sh start.sh

请保留启动窗口。若浏览器没有自动打开，请复制窗口中的完整本机地址到浏览器。
地址含本次会话凭据，请勿分享。按 Ctrl+C 停止服务，关闭浏览器标签页后服务仍会运行。

新建实验使用合成数据。审核和回滚仅影响本地演示版本库，不会调用模型或发布版本。
首次使用可选择“引导演练”。根据提示审批、回滚、修订经验，再查看六代实验的退化。
服务重启后，可在“引导演练”中选择已完成的四代与六代实验，按记录继续。
“综合报告”生成可离线阅读和打印的 HTML，跨实验对比页还能导出含对比结果的报告。
反馈只下载到本机，分享前请检查内容。
“经验修订”可定位冲突和保存待审草案，草案不会自动进入当前版本。
“运行记录”可查看进度，失败后可沿用参数新建独立实验。请保留原实验目录。
“模型预检”只检查配置，无需密钥。请勿填写敏感信息。
数据默认保存在用户主目录下的 OuterLoop/experiments，退出后保留。
可用 --workspace 指定独立工作目录，用 --attach 只读加载已有系列的 series 目录。
端口由系统自动选择，也可用 --port 指定。--no-browser 可关闭浏览器自动启动。

命令行示例（Windows 使用 py -3 替代 python3）
python3 -I -S -X utf8 OuterLoop.pyz --no-browser --workspace "./experiments"
python3 -I -S -X utf8 OuterLoop.pyz --attach "./demo-history/series"
"""


def _zip(entries: dict[str, bytes]) -> bytes:
    """Write fixed timestamps, sorted paths and platform-independent permissions."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in sorted(entries.items()):
            info = zipfile.ZipInfo(path)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | (0o755 if path == "start.sh" else 0o644)) << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def _runtime(wheel: zipfile.ZipFile, version: str) -> dict[str, bytes]:
    names = wheel.namelist()
    if len(set(names)) != len(names):
        raise ValueError("duplicate wheel entries")
    info = f"outerloop-{version}.dist-info/"
    rows = csv.reader(io.StringIO(wheel.read(info + "RECORD").decode("utf-8")))
    records = {}
    for name, digest, size in rows:
        if name in records:
            raise ValueError("duplicate wheel record")
        records[name] = (digest, size)

    def verified(name: str) -> bytes:
        entry = wheel.getinfo(name)
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise ValueError("unexpected link in wheel")
        data = wheel.read(entry)
        pin = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        if not data or records.get(name) != ("sha256=" + pin, str(len(data))):
            raise ValueError(f"missing or inconsistent wheel record for {name}")
        return data

    metadata = BytesParser().parsebytes(verified(info + "METADATA"), headersonly=True)
    if metadata.get("Name") != "outerloop" or metadata.get("Version") != version:
        raise ValueError("unexpected package name or version")
    for dep in metadata.get_all("Requires-Dist", []):
        if not re.fullmatch(r"""[^;]+;\s*extra\s*==\s*["'][\w.-]+["']""", dep):
            raise ValueError("workbench requires a wheel with no mandatory dependencies")
    if b"Root-Is-Purelib: true" not in verified(info + "WHEEL").splitlines():
        raise ValueError("workbench requires a pure Python wheel")

    # Traverse only imports in the flat package. No checkout, venv, user data,
    # cached bytecode or unrelated files enter the application archive.
    files = {"outerloop/" + item: verified("outerloop/" + item) for item in _RESOURCES}
    pending = {"__init__", "cli", "workbench", "workbench_http", "series_html", "offline_history"}
    while pending:
        module = pending.pop()
        path = f"outerloop/{module}.py"
        if path in files:
            continue
        files[path] = verified(path)
        for node in ast.walk(ast.parse(files[path], filename=path)):
            if isinstance(node, ast.ImportFrom):
                if node.level == 1 and node.module:
                    pending.add(node.module)
                elif not node.level and node.module and node.module.startswith("outerloop."):
                    pending.add(node.module.removeprefix("outerloop."))
            elif isinstance(node, ast.Import):
                pending.update(
                    item.name.removeprefix("outerloop.")
                    for item in node.names
                    if item.name.startswith("outerloop.")
                )
    return files


def package(wheel: Path, output: Path) -> str:
    if wheel.is_dir():
        choices = list(wheel.glob("outerloop-*.whl"))
        if len(choices) != 1:
            raise ValueError("supply exactly one OuterLoop wheel")
        wheel = choices[0]
    match = re.fullmatch(r"outerloop-([\w.+]+)-py3-none-any\.whl", wheel.name)
    if wheel.is_symlink() or not wheel.is_file() or not match:
        raise ValueError("expected a local outerloop-*-py3-none-any.whl")
    if output.suffix.lower() != ".zip" or output.exists() or output.is_symlink():
        raise ValueError("specify a new .zip destination")
    with zipfile.ZipFile(wheel) as source:
        runtime = _runtime(source, match[1])
    app = _zip({"__main__.py": _ENTRY.encode(), **runtime})
    bundle = _zip(
        {
            "OuterLoop.pyz": app,
            "start.cmd": _WINDOWS.replace("\n", "\r\n").encode(),
            "start.sh": _POSIX.encode(),
            "README.txt": _README.encode(),
        }
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    stream = output.open("xb")
    try:
        with stream:
            stream.write(bundle)
    except OSError:
        output.unlink(missing_ok=True)
        raise
    return hashlib.sha256(bundle).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=Path, help="wheel file or dist directory")
    parser.add_argument("--output", required=True, type=Path, help="new ZIP path")
    args = parser.parse_args()
    try:
        digest = package(args.wheel, args.output)
    except (OSError, ValueError, KeyError, SyntaxError, csv.Error, zipfile.BadZipFile) as exc:
        print(f"workbench packaging failed: {exc}", file=sys.stderr)
        return 3
    print(f"sha256={digest}  {args.output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
