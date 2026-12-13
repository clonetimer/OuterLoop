"""Paired verification: report every repetition, never cherry-pick.

Usage:
    python tools/verify_pair.py examples/paired

The directory must contain per-arm per-item tables:
    per_item_without.csv, per_item_with.csv
Columns: arm,item_id,verdict,score (verdict/score are the task's own verifier
output; this tool never re-scores and never judges quality).
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

FIELDS = ("arm", "item_id", "verdict", "score")


def load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: expected columns {FIELDS}, got {reader.fieldnames}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"{path}: empty table")
    return rows


def analyze(with_rows: list[dict], without_rows: list[dict]) -> dict:
    by_arm = {
        "with": {r["item_id"]: float(r["score"]) for r in with_rows},
        "without": {r["item_id"]: float(r["score"]) for r in without_rows},
    }
    problems = []
    for arm, rows in by_arm.items():
        if len(rows) != len([r for r in (with_rows if arm == "with" else without_rows)]):
            problems.append(f"{arm}: duplicate item_ids")
    common = sorted(set(by_arm["with"]) & set(by_arm["without"]))
    only_with = sorted(set(by_arm["with"]) - set(by_arm["without"]))
    only_without = sorted(set(by_arm["without"]) - set(by_arm["with"]))
    if only_with or only_without:
        problems.append(f"unpaired items: with-only={only_with}, without-only={only_without}")
    if problems:
        raise ValueError("; ".join(problems))

    per_item = []
    for item_id in common:
        a, b = by_arm["with"][item_id], by_arm["without"][item_id]
        per_item.append({"item_id": item_id, "with": a, "without": b, "delta": a - b})

    n = len(common)
    mean_with = sum(r["with"] for r in per_item) / n
    mean_without = sum(r["without"] for r in per_item) / n
    return {
        "n_pairs": n,
        "mean_with": mean_with,
        "mean_without": mean_without,
        "delta": mean_with - mean_without,
        "per_item": per_item,
        "verdict_text": (
            "A single paired run is a point estimate, not evidence of stable improvement. "
            "Report all repetitions row by row; do not select the best one."
        ),
    }


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else "examples/paired")
    result = analyze(load(root / "per_item_with.csv"), load(root / "per_item_without.csv"))

    print(f"{'item_id':16s} {'with':>8s} {'without':>8s} {'delta':>8s}")
    print("-" * 44)
    for row in result["per_item"]:
        print(f"{row['item_id']:16s} {row['with']:8.3f} {row['without']:8.3f} {row['delta']:+8.3f}")
    print()
    print(f"pairs           : {result['n_pairs']}")
    print(f"mean with       : {result['mean_with']:.6f}")
    print(f"mean without    : {result['mean_without']:.6f}")
    print(f"delta           : {result['delta']:+.6f}")
    print()
    print(result["verdict_text"])

    out = root / "pair_report.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
