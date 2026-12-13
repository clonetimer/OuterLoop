from __future__ import annotations

import argparse
import json
from pathlib import Path

from .inspect_ai import read_inspect_samples


def main() -> int:
    parser = argparse.ArgumentParser(prog="outerloop")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect_log = commands.add_parser("inspect-log", help="export original Inspect sample scores")
    inspect_log.add_argument("log_path", type=Path)
    inspect_log.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "inspect-log":
        rows = read_inspect_samples(args.log_path)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\\n",
            encoding="utf-8",
        )
        print(f"exported {len(rows)} original Inspect sample scores to {args.output}")
        return 0
    return 2
