"""Offline comparison of OuterLoop SPDX inventories against operator-supplied rules."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

from .comparison import read_json
from .identity import sha256_bytes
from .sbom import _normalized


@dataclass(frozen=True)
class _Package:
    family: str
    name: str
    version: str
    arch: str
    purl: str

    @property
    def key(self) -> tuple[str, str, str]:
        name = _normalized(self.name) if self.family == "pypi" else self.name
        return self.family, name, self.arch


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or value.strip() != value or not value.isprintable():
        raise ValueError(f"invalid {field}")
    return value


def _package(purl: str) -> _Package:
    """Accept only the two purl forms emitted by sbom-create, including its escaping."""
    _text(purl, "purl")
    decoded = unquote(purl)
    py = re.fullmatch(
        r"pkg:pypi/([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)@([vV]?[0-9][A-Za-z0-9._+!-]*)",
        decoded,
    )
    if py:
        name, version = py.groups()
        if purl == f"pkg:pypi/{name}@{quote(version, safe='-._+')}":
            return _Package("pypi", name, version, "", purl)
    deb = re.fullmatch(
        r"pkg:deb/debian/([a-z0-9][a-z0-9+.-]*)@([0-9][A-Za-z0-9.+:~-]*)\?arch=([a-z0-9][a-z0-9-]*)",
        decoded,
    )
    if deb:
        name, version, arch = deb.groups()
        if purl == f"pkg:deb/debian/{quote(name, safe='')}@{quote(version, safe='')}?arch={arch}":
            return _Package("debian", name, version, arch, purl)
    raise ValueError("expected a fully versioned OuterLoop PyPI or Debian purl")


def _inventory(raw: bytes) -> dict[tuple[str, str, str], _Package]:
    doc = read_json(raw)
    entries = doc.get("packages")
    if doc.get("spdxVersion") != "SPDX-2.3" or doc.get("SPDXID") != "SPDXRef-DOCUMENT":
        raise ValueError("expected an SPDX 2.3 document")
    _text(doc.get("documentNamespace"), "documentNamespace")
    if not isinstance(entries, list) or not entries:
        raise ValueError("expected nonempty SPDX packages")
    ids = {"SPDXRef-DOCUMENT"}
    result = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise TypeError("expected package object")
        identifier = _text(entry.get("SPDXID"), "package SPDXID")
        if identifier in ids or not re.fullmatch(r"SPDXRef-[A-Za-z0-9.-]+", identifier):
            raise ValueError("invalid or duplicate package SPDXID")
        ids.add(identifier)
        refs = entry.get("externalRefs")
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
            raise ValueError("expected exactly one package reference")
        ref = refs[0]
        if ref.get("referenceType") != "purl" or ref.get("referenceCategory") != "PACKAGE-MANAGER":
            raise ValueError("expected a package-manager purl")
        package = _package(ref.get("referenceLocator"))
        if package.name != entry.get("name") or package.version != entry.get("versionInfo"):
            raise ValueError("SPDX package fields disagree with purl")
        if package.key in result:
            raise ValueError("ambiguous package identity within inventory")
        result[package.key] = package
    return result


def _rules(raw: bytes) -> tuple[str, list[tuple[_Package, dict]]]:
    doc = read_json(raw)
    if set(doc) != {"schema_version", "policy_id", "rules"}:
        raise ValueError("invalid policy fields")
    if type(doc["schema_version"]) is not int or doc["schema_version"] != 1:
        raise ValueError("unsupported policy schema_version")
    policy_id = _text(doc["policy_id"], "policy_id")
    if not isinstance(doc["rules"], list) or not doc["rules"]:
        raise ValueError("expected at least one operator rule")
    ids, targets = set(), set()
    result = []
    for rule in doc["rules"]:
        if not isinstance(rule, dict) or set(rule) != {"id", "action", "purl", "reason"}:
            raise ValueError("invalid rule fields")
        identifier = _text(rule["id"], "rule ID")
        _text(rule["reason"], "rule reason")
        if rule["action"] not in ("block", "review"):
            raise ValueError("action must be block or review")
        package = _package(rule["purl"])
        target = package.key, package.version
        if identifier in ids or target in targets:
            raise ValueError("duplicate rule ID or package target")
        ids.add(identifier)
        targets.add(target)
        result.append((package, rule))
    return policy_id, result


def _architectures(packages):
    result = defaultdict(set)
    for package in packages.values():
        if package.family == "debian":
            result[package.name].add(package.arch)
    return result


def review_sbom(baseline: bytes, candidate: bytes, rules: bytes) -> dict:
    """Check every candidate package, even if its version did not change."""
    before, after = _inventory(baseline), _inventory(candidate)
    policy_id, targets = _rules(rules)
    previous = Counter(p.family for p in before.values())
    current = Counter(p.family for p in after.values())
    missing = sorted((set(previous) | {p.family for p, _ in targets}) - current.keys())
    matches = []
    for target, rule in targets:
        package = after.get(target.key)
        if package and package.version == target.version:
            matches.append(rule | {"candidate_purl": package.purl})
    decision = "no_listed_match"
    if missing or any(item["action"] == "block" for item in matches):
        decision = "block"
    elif matches:
        decision = "review"
    old_arch, new_arch = _architectures(before), _architectures(after)
    return {
        "schema_version": 1,
        "input_sha256": {
            "baseline": sha256_bytes(baseline),
            "candidate": sha256_bytes(candidate),
            "rules": sha256_bytes(rules),
        },
        "policy_id": policy_id,
        "rule_count": len(targets),
        "package_counts": {"baseline": dict(previous), "candidate": dict(current)},
        "missing_scopes": missing,
        "added": sorted(after[key].purl for key in after.keys() - before.keys()),
        "removed": sorted(before[key].purl for key in before.keys() - after.keys()),
        "version_changes": [
            {"baseline": before[key].purl, "candidate": after[key].purl}
            for key in sorted(before.keys() & after.keys())
            if before[key].version != after[key].version
        ],
        "architecture_changes": [
            {"name": name, "baseline": sorted(old_arch[name]), "candidate": sorted(new_arch[name])}
            for name in sorted(old_arch.keys() & new_arch.keys())
            if old_arch[name] != new_arch[name]
        ],
        "matches": sorted(matches, key=lambda rule: rule["id"]),
        "decision": decision,
        "vulnerability_status": "unknown",
        "scope": "Offline operator rules only. No vulnerability database was queried.",
    }


def add_sbom_review_parser(commands) -> None:
    parser = commands.add_parser(
        "sbom-review", help="compare SPDX inventories against offline rules"
    )
    for field in ("baseline", "candidate", "rules", "output"):
        parser.add_argument(f"--{field}", type=Path, required=True)


def run_sbom_review(args: argparse.Namespace) -> int:
    try:
        files = [args.baseline, args.candidate, args.rules]
        if any(path.is_symlink() or not path.is_file() for path in files):
            raise ValueError("inputs must be regular files")
        result = review_sbom(*(path.read_bytes() for path in files))
        output = json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(output)
    except (OSError, TypeError, ValueError) as exc:
        print(f"sbom-review rejected: {exc}", file=sys.stderr)
        return 3
    print(
        f"decision={result['decision']} matches={len(result['matches'])} vulnerability_status=unknown"
    )
    return 0 if result["decision"] == "no_listed_match" else 3
