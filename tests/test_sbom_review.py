import hashlib
import json
from types import SimpleNamespace

import pytest

from outerloop.cli import main
from outerloop.sbom import _debian_packages, create_python_environment_sbom
from outerloop.sbom_review import review_sbom


def encoded(value):
    return json.dumps(value, sort_keys=True).encode()


def inventory(py=("Demo_lib", "1.0"), deb=()):
    report = create_python_environment_sbom(
        distributions=[SimpleNamespace(metadata={"Name": py[0]}, version=py[1], requires=[])]
        if py
        else []
    )
    if deb:
        rows = "\n".join(f"installed\tlibdemo++\t{version}\t{arch}" for arch, version in deb)
        report["packages"].extend(_debian_packages(rows))
    return report


def rule(purl="pkg:pypi/demo-lib@1.0", action="review", identifier="example"):
    return {"id": identifier, "action": action, "purl": purl, "reason": "Offline test fixture"}


def policy(*items):
    return encoded({"schema_version": 1, "policy_id": "test-policy", "rules": list(items)})


def test_diff_distinguishes_debian_architecture_from_version_and_checks_unchanged_packages():
    old = encoded(inventory(deb=[("amd64", "1"), ("i386", "2")]))
    new = encoded(inventory(deb=[("amd64", "2:3+4"), ("arm64", "2")]))
    purl = "pkg:deb/debian/libdemo%2B%2B@2%3A3%2B4?arch=amd64"
    rules = policy(rule(), rule(purl, "block", "architecture-specific"))
    report = review_sbom(old, new, rules)
    assert report["package_counts"]["candidate"] == {"pypi": 1, "debian": 2}
    assert report["decision"] == "block"
    assert report["matches"][0]["candidate_purl"] == purl
    assert report["matches"][1]["candidate_purl"] == "pkg:pypi/Demo_lib@1.0"
    assert report["added"] == ["pkg:deb/debian/libdemo%2B%2B@2?arch=arm64"]
    assert report["removed"] == ["pkg:deb/debian/libdemo%2B%2B@2?arch=i386"]
    assert report["version_changes"] == [
        {"baseline": "pkg:deb/debian/libdemo%2B%2B@1?arch=amd64", "candidate": purl}
    ]
    assert report["architecture_changes"] == [
        {"name": "libdemo++", "baseline": ["amd64", "i386"], "candidate": ["amd64", "arm64"]}
    ]
    assert report["input_sha256"] == {
        key: hashlib.sha256(raw).hexdigest()
        for key, raw in (("baseline", old), ("candidate", new), ("rules", rules))
    }


def test_exact_target_no_version_inference_or_cross_arch_matching():
    old = encoded(inventory(deb=[("amd64", "1")]))
    new = encoded(inventory(py=("DEMO.Lib", "1.0+local"), deb=[("arm64", "1")]))
    rules = policy(rule(), rule("pkg:deb/debian/libdemo%2B%2B@1?arch=amd64", "block", "r2"))
    report = review_sbom(old, new, rules)
    assert report["matches"] == []
    assert report["decision"] == "no_listed_match"
    assert report["vulnerability_status"] == "unknown"
    assert report["version_changes"] == [
        {"baseline": "pkg:pypi/Demo_lib@1.0", "candidate": "pkg:pypi/DEMO.Lib@1.0+local"}
    ]
    assert "passed" not in report


@pytest.mark.parametrize("scope", ["debian", "pypi"])
def test_scope_loss_blocks_even_without_matching_rule(scope):
    old = encoded(inventory(deb=[("amd64", "1")]))
    new = encoded(inventory() if scope == "debian" else inventory(py=None, deb=[("amd64", "1")]))
    report = review_sbom(old, new, policy(rule("pkg:pypi/other@1")))
    assert report["decision"] == "block"
    assert report["missing_scopes"] == [scope]
    assert not report["matches"]


def test_policy_targeting_absent_scope_blocks_even_when_baseline_also_lacks_it():
    data = encoded(inventory())
    report = review_sbom(data, data, policy(rule("pkg:deb/debian/demo@1?arch=all")))
    assert report["missing_scopes"] == ["debian"]
    assert report["decision"] == "block"


@pytest.mark.parametrize(
    "raw",
    [
        policy(),
        policy(rule(), rule("pkg:pypi/demo.Lib@1.0", "block", "d2")),
        policy(rule(), rule("pkg:pypi/x@2")),
        policy(rule(action="skip")),
        policy(rule() | {"extra": True}),
        policy(rule() | {"reason": ""}),
        policy(rule("pkg:pypi/example@*")),
        policy(rule("pkg:pypi/example@NOASSERTION")),
        policy(rule("pkg:pypi/example@>=1")),
        policy(rule("pkg:pypi/example@1#fragment")),
        policy(rule("pkg:npm/example@1")),
        policy(rule("pkg:deb/debian/demo@1")),
        policy(rule("pkg:deb/debian/demo@1?arch=arm&x=1")),
        policy(rule("pkg:deb/debian/lib++@1?arch=all")),
        policy(rule("pkg:pypi/example@1%ZZ")),
        policy(rule()).replace(b'"schema_version": 1', b'"schema_version": true'),
        policy(rule()).replace(b'"schema_version": 1', b'"schema_version": 1,"schema_version": 1'),
    ],
)
def test_invalid_policies_rejected(raw):
    data = encoded(inventory())
    with pytest.raises((ValueError, TypeError)):
        review_sbom(data, data, raw)


@pytest.mark.parametrize(
    "problem",
    [
        "schema",
        "namespace",
        "empty",
        "version",
        "name",
        "duplicate_id",
        "duplicate_ref",
        "empty_ref",
        "wrong_ref",
        "wrong_category",
        "alias",
        "missing_purl",
        "dup_key",
    ],
)
def test_ambiguous_or_malformed_sbom_rejected_in_either_position(problem):
    doc = inventory()
    package = doc["packages"][0]
    refs = package["externalRefs"]
    if problem == "schema":
        doc["spdxVersion"] = "SPDX-2.2"
    elif problem == "namespace":
        del doc["documentNamespace"]
    elif problem == "empty":
        doc["packages"] = []
    elif problem == "version":
        package["versionInfo"] = "2"
    elif problem == "name":
        package["name"] = "other"
    elif problem == "duplicate_id":
        doc["packages"].append(package)
    elif problem == "duplicate_ref":
        refs.append(refs[0])
    elif problem == "empty_ref":
        refs.clear()
    elif problem == "wrong_ref":
        refs[0]["referenceType"] = "other"
    elif problem == "wrong_category":
        refs[0]["referenceCategory"] = "OTHER"
    elif problem == "alias":
        doc["packages"].extend(inventory(py=("demo.lib", "2"))["packages"])
    elif problem == "missing_purl":
        del refs[0]["referenceLocator"]
    malformed = encoded(doc)
    if problem == "dup_key":
        malformed = b'{"packages":[],' + malformed[1:]
    valid = encoded(inventory())
    for arms in ((malformed, valid), (valid, malformed)):
        with pytest.raises((TypeError, ValueError)):
            review_sbom(*arms, policy(rule()))


@pytest.mark.parametrize(
    "target,status,expected",
    [
        (rule(), 3, "review"),
        (rule(action="block"), 3, "block"),
        (rule("pkg:pypi/demo-lib@1.1"), 0, "no_listed_match"),
    ],
)
def test_cli_reports_exact_decision_without_overwrite(
    tmp_path, monkeypatch, target, status, expected
):
    baseline, candidate, rules, output = [
        tmp_path / f"{name}.json" for name in ("b", "c", "r", "o")
    ]
    baseline.write_bytes(encoded(inventory()))
    candidate.write_bytes(encoded(inventory()))
    rules.write_bytes(policy(target))
    args = [
        "outerloop",
        "sbom-review",
        "--baseline",
        str(baseline),
        "--candidate",
        str(candidate),
        "--rules",
        str(rules),
        "--output",
        str(output),
    ]
    monkeypatch.setattr("sys.argv", args)
    assert main() == status
    report = output.read_bytes()
    assert json.loads(report)["decision"] == expected
    rules.write_bytes(policy(rule("pkg:pypi/other@5")))
    assert main() == 3
    assert output.read_bytes() == report
    args[-1] = str(candidate)
    original = candidate.read_bytes()
    assert main() == 3
    assert candidate.read_bytes() == original
    output.unlink()
    args[-1] = str(output)
    rules.write_bytes(b"{}")
    assert main() == 3
    assert not output.exists()
    rules.unlink()
    rules.symlink_to(candidate)
    assert main() == 3
    assert not output.exists()
