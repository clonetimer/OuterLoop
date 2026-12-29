"""Local workbench. Write operations are confined to new, synthetic experiments."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from .comparison import read_json
from .experiment_compare import load_experiment_series
from .identity import sha256_bytes
from .offline_history import BUDGET, MODEL, build_demo
from .registry import ContentRegistry
from .series_trends import analyze_series_trends
from .workbench_jobs import RunQueue, options, publish_record

_ID = re.compile("[a-f0-9]{16}")
_INVALID = (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError)


def _bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("记录文件缺失或路径不安全")
    return path.read_bytes()


def _directory(path: Path) -> Path:
    if path.is_symlink() or not path.is_dir():
        raise ValueError("实验目录不可用")
    return path


def _report(series: Path) -> dict:
    roots = sorted(_directory(series).glob("generation-[0-9][0-9][0-9]"))
    return analyze_series_trends(roots, series_state=series / "series-state.json")


def _label(value: str, length: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= length:
        raise ValueError(f"请填写 1 至 {length} 个字符")
    if not value.strip().isprintable():
        raise ValueError("请使用单行可见文字")
    return value.strip()


def _registry_snapshot(root: Path, report: dict) -> dict:
    """Validate immutable decisions and replay only allowed post-experiment transitions."""
    path = _directory(root / "synthetic-registry")
    _directory(path / "versions")
    registry = ContentRegistry(path)
    if (path / ".activation.lock").exists():
        raise ValueError("版本库正在写入或上次写入中断")
    gens = report["generations"]
    initial = gens[:-1]
    current = gens[-1]
    pending = None
    if current["decision"]["status"] == "awaiting_human_approval":
        pending = current["version"]
    elif current["decision"]["status"] != "rejected":
        raise ValueError("缺少有效的末代审核记录")
    if any(g["decision"]["status"] != "promoted" for g in initial):
        raise ValueError("此前代次未激活")
    versions = {g["version"]: g for g in gens}
    for i, g in enumerate(gens, 1):
        if g["version"] != f"v{i}" or g["parent_version"] != (f"v{i - 1}" if i > 1 else None):
            raise ValueError("演示版本顺序不一致")
        manifest = registry._verify_version(g["version"])
        if manifest["tree_sha256"] != g["tree_sha256"]:
            raise ValueError("登记内容与冻结内容不一致")

    raw = _bytes(registry.history_file)
    events = [read_json(row) for row in raw.splitlines()]
    if len(events) < len(initial) or read_json(_bytes(registry.active_file)) != events[-1]:
        raise ValueError("当前指针与历史记录不一致")
    active, history = None, []
    for i, event in enumerate(events):
        version, action = event.get("version"), event.get("action")
        g = versions.get(version)
        approval = event.get("approval")
        if (
            g is None
            or event.get("tree_sha256") != g["tree_sha256"]
            or not isinstance(approval, str)
            or not approval.strip()
            or not isinstance(event.get("activated_at"), str)
        ):
            raise ValueError("版本库操作记录无效")
        if i < len(initial):
            if (
                action != "activate"
                or version != initial[i]["version"]
                or (approval != f"synthetic-fixture-only-{version}")
            ):
                raise ValueError("初始演示历史不完整")
        elif not approval.startswith("workbench-demo:") or not approval.split(":", 1)[1].strip():
            raise ValueError("缺少演示审核记录")
        elif action == "activate":
            if version != pending or current["parent_version"] != active:
                raise ValueError("未授权的版本切换")
            pending = None
        elif action == "rollback":
            if g not in initial or g["index"] >= versions[active]["index"]:
                raise ValueError("目标不在已激活的历史版本中")
            pending = None
        else:
            raise ValueError("无法识别的操作")
        active = version
        history.append(
            {
                "version": version,
                "action": action,
                "at": event["activated_at"],
                "fixture": i < len(initial),
            }
        )
    return {
        "active": active,
        "pending": pending,
        "history": history,
        "revision": sha256_bytes(report["series"]["state_sha256"].encode() + raw),
        "rollback": [
            g["version"] for g in reversed(initial) if g["index"] < versions[active]["index"]
        ],
    }


class Workspace:
    """A trusted local data directory plus explicitly attached read-only series."""

    def __init__(self, root: Path, attached=()):
        self.root = root.resolve()
        self.sources = {}
        self.lock = threading.RLock()
        for path in attached:
            source = _directory(Path(path)).resolve()
            if source.is_relative_to(self.root) or self.root.is_relative_to(source):
                raise ValueError("只读实验与工作目录必须分开")
            self.sources["ref-" + sha256_bytes(str(source).encode())[:16]] = source

        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root != _directory(root).resolve():
            raise ValueError("工作目录已变化")
        self.jobs = RunQueue(self.root, self._verified)

    def _verified(self, key):
        try:
            self.view(key)
        except _INVALID:
            return False
        return True

    def start(self, name: str, generations: int, limit: int, budget: int = BUDGET) -> dict:
        return self.jobs.start(self._create, options(name, generations, limit, budget))

    def create(self, name: str, generations: int, limit: int, budget: int = BUDGET) -> dict:
        key = self.jobs.run(self._create, options(name, generations, limit, budget))
        return self.view(key)

    def _create(self, key: str, settings: dict, progress=None):
        root = _directory(self.root) / key
        build_demo(
            root,
            generations=settings["generations"],
            historical_limit=settings["limit"] / 100,
            pause_final=True,
            max_context_bytes=settings["budget"],
            progress=progress,
        )
        state = _bytes(root / "series/series-state.json")
        marker = {
            "type": "outerloop-synthetic-v1",
            "name": settings["name"],
            "id": key,
            "created": datetime.now(timezone.utc).isoformat(),
            "series_sha256": sha256_bytes(state),
        }
        with self.lock:
            self._local_view(key, root, marker)
            publish_record(
                root / "experiment.json",
                json.dumps(marker, ensure_ascii=False).encode(),
                exclusive=True,
            )

    def view(self, key: str) -> dict:
        if not isinstance(key, str):
            raise TypeError("无效的实验编号")
        with self.lock:
            if key in self.sources:
                src = self.sources[key]
                trend = load_experiment_series(src)
                return {
                    "id": key,
                    "name": src.parent.name + " / " + src.name,
                    "readonly": True,
                    "created": "",
                    "trend": trend,
                    "history": [],
                    "pending": None,
                    "rollback": [],
                    "active": None,
                    "revision": None,
                }
            if not _ID.fullmatch(key):
                raise ValueError("无效的实验编号")
            root = _directory(_directory(self.root) / key)
            marker = read_json(_bytes(root / "experiment.json"))
            return self._local_view(key, root, marker)

    def _local_view(self, key: str, root: Path, marker: dict) -> dict:
        if marker.get("type") != "outerloop-synthetic-v1" or marker.get("id") != key:
            raise ValueError("无效的演示记录")
        if datetime.fromisoformat(marker["created"]).tzinfo is None:
            raise ValueError("无效的创建时间")
        trend = _report(root / "series")
        if (
            trend["provenance"]["model_spec"] != MODEL
            or trend["series"]["state_sha256"] != marker["series_sha256"]
            or not 2 <= len(trend["generations"]) <= 6
        ):
            raise ValueError("演示记录与原始摘要不一致")
        return {
            "id": key,
            "name": _label(marker["name"], 48),
            "created": marker["created"],
            "readonly": False,
            "trend": trend,
            **_registry_snapshot(root, trend),
        }

    def list(self) -> list[dict]:
        items = []
        with self.lock:
            ids = [p.name for p in _directory(self.root).iterdir() if _ID.fullmatch(p.name)]
            for key in [*ids, *self.sources]:
                if key not in self.sources and not (self.root / key / "experiment.json").is_file():
                    continue
                try:
                    run = self.view(key)
                    items.append(
                        {
                            **{k: run[k] for k in ("name", "id", "created", "readonly")},
                            "generations": len(run["trend"]["generations"]),
                        }
                    )
                except _INVALID:
                    items.append({"id": key, "name": key, "invalid": True, "created": ""})
        return sorted(items, key=lambda x: x["created"], reverse=True)

    def decide(self, key: str, revision: str, action: str, version: str, note: str) -> dict:
        if not isinstance(key, str) or not _ID.fullmatch(key):
            raise ValueError("只读实验无法写入")
        note = _label(note, 160)
        with self.lock:
            root = _directory(_directory(self.root) / key)
            lock = root / ".review.lock"
            lock.mkdir(mode=0o700)
            try:
                run = self.view(key)
                if run["revision"] != revision:
                    raise ValueError("版本已变化，请刷新后重新审核")
                if not isinstance(version, str) or not version:
                    raise ValueError("缺少目标版本")
                registry = ContentRegistry(root / "synthetic-registry")
                if action == "approve" and version == run["pending"]:
                    apply = registry.activate
                elif action == "rollback" and version in run["rollback"]:
                    apply = registry.rollback
                else:
                    raise ValueError("目标版本未通过检查或不符合操作条件")
                apply(version, approval="workbench-demo:" + note, gate_passed=True)
                return self.view(key)
            finally:
                lock.rmdir()
