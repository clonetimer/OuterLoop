import json
from types import SimpleNamespace

import pytest

from outerloop.sbom import create_python_environment_sbom, write_python_environment_sbom


def _dist(name, version, requires=()):
    return SimpleNamespace(
        metadata={"Name": name},
        version=version,
        requires=list(requires),
    )


def test_spdx_sbom_includes_installed_distributions_and_dependency_edges():
    report = create_python_environment_sbom(
        distributions=[
            _dist("OuterLoop", "0.1.0.dev1", ["cryptography>=42", "inspect-ai>=0.3"]),
            _dist("cryptography", "45.0"),
            _dist("inspect-ai", "0.3.100"),
        ]
    )
    assert report["spdxVersion"] == "SPDX-2.3"
    assert report["dataLicense"] == "CC0-1.0"
    assert len(report["packages"]) == 3
    edges = {
        (item["spdxElementId"], item["relatedSpdxElement"])
        for item in report["relationships"]
        if item["relationshipType"] == "DEPENDS_ON"
    }
    outerloop_id = next(p["SPDXID"] for p in report["packages"] if p["name"] == "OuterLoop")
    crypto_id = next(p["SPDXID"] for p in report["packages"] if p["name"] == "cryptography")
    inspect_id = next(p["SPDXID"] for p in report["packages"] if p["name"] == "inspect-ai")
    assert (outerloop_id, crypto_id) in edges
    assert (outerloop_id, inspect_id) in edges


def test_spdx_sbom_namespace_is_stable_for_same_inventory():
    distributions = [_dist("OuterLoop", "0.1.0"), _dist("pytest", "9.0")]
    first = create_python_environment_sbom(distributions=distributions)
    second = create_python_environment_sbom(distributions=list(reversed(distributions)))
    assert first["documentNamespace"] == second["documentNamespace"]
    assert [p["SPDXID"] for p in first["packages"]] == [
        p["SPDXID"] for p in second["packages"]
    ]


def test_spdx_sbom_rejects_conflicting_installed_versions():
    with pytest.raises(ValueError, match="multiple installed versions"):
        create_python_environment_sbom(
            distributions=[_dist("demo_pkg", "1.0"), _dist("demo-pkg", "2.0")]
        )


def test_spdx_sbom_writer_refuses_overwrite_and_writes_json(tmp_path):
    output = tmp_path / "sbom.spdx.json"
    report = write_python_environment_sbom(output)
    assert json.loads(output.read_text(encoding="utf-8"))["documentNamespace"] == report["documentNamespace"]
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        write_python_environment_sbom(output)


def test_optional_dpkg_inventory_preserves_arch_and_namespace(tmp_path, monkeypatch):
    from outerloop.cli import main

    rows = [
        "installed\tlibdemo++\t1:2+3\tamd64",
        "config-files\tremoved\t123\tall",
        "installed\tlibdemo++\t1:2+3\tarm64",
    ]

    def query(cmd, **kwargs):
        assert cmd[:2] == ["dpkg-query", "-W"]
        assert kwargs["check"] and kwargs["timeout"] == 30
        return SimpleNamespace(stdout="\n".join(rows))

    monkeypatch.setattr("outerloop.sbom.subprocess.run", query)
    output = tmp_path / "image.json"
    monkeypatch.setattr("sys.argv", [
        "outerloop", "sbom-create", "--include-dpkg", "--output", str(output),
    ])
    assert main() == 0
    report = json.loads(output.read_bytes())
    debs = [p for p in report["packages"] if p["SPDXID"].startswith("SPDXRef-Deb-")]
    assert len(debs) == 2
    assert debs[0]["externalRefs"][0]["referenceLocator"] == (
        "pkg:deb/debian/libdemo%2B%2B@1%3A2%2B3?arch=amd64"
    )
    assert len({p["SPDXID"] for p in debs}) == 2
    assert {p["SPDXID"] for p in debs} <= {
        rel["relatedSpdxElement"] for rel in report["relationships"]
        if rel["relationshipType"] == "DESCRIBES"
    }
    rows.reverse()
    repeat = write_python_environment_sbom(tmp_path / "next", include_dpkg=True)
    assert repeat["documentNamespace"] == report["documentNamespace"]
    assert create_python_environment_sbom()["documentNamespace"] != report["documentNamespace"]


@pytest.mark.parametrize("rows", [
    "", "invalid", "installed\tbad name\t1\tall", "installed\tpkg\t\tall",
    "installed\tpkg\t1\tall\ninstalled\tpkg\t2\tall",
])
def test_bad_dpkg_inventory_never_creates_partial_sbom(tmp_path, monkeypatch, rows):
    monkeypatch.setattr("outerloop.sbom.subprocess.run",
                        lambda *args, **kwargs: SimpleNamespace(stdout=rows))
    with pytest.raises(ValueError):
        write_python_environment_sbom(tmp_path / "sbom", include_dpkg=True)
    assert not (tmp_path / "sbom").exists()
