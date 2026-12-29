"""Generate a reproducible SPDX 2.3 inventory of installed Python distributions."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from importlib import metadata
from urllib.parse import quote


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def create_python_environment_sbom(
    *,
    document_name: str = "OuterLoop Python environment",
    distributions=None,
) -> dict:
    """Create an SPDX 2.3 package inventory from installed distribution metadata.

    This inventories Python distributions only; it does not inspect OS packages,
    native libraries, runtime-loaded files, or the host kernel.
    """
    source = metadata.distributions() if distributions is None else distributions
    inventory = {}
    requirements = {}
    for dist in source:
        name = dist.metadata.get("Name")
        version = dist.version
        if not isinstance(name, str) or not name.strip() or not isinstance(version, str):
            continue
        key = _normalized(name)
        if key in inventory and inventory[key]["version"] != version:
            raise ValueError(f"multiple installed versions of distribution: {name}")
        inventory[key] = {"name": name, "version": version}
        requirements[key] = list(dist.requires or [])

    packages = []
    spdx_ids = {}
    for key, item in sorted(inventory.items()):
        suffix = hashlib.sha256(f"{key}@{item['version']}".encode()).hexdigest()[:12]
        spdx_id = f"SPDXRef-Package-{suffix}"
        spdx_ids[key] = spdx_id
        packages.append({
            "name": item["name"],
            "SPDXID": spdx_id,
            "versionInfo": item["version"],
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": "NOASSERTION",
            "copyrightText": "NOASSERTION",
            "externalRefs": [{
                "referenceCategory": "PACKAGE-MANAGER",
                "referenceType": "purl",
                "referenceLocator": (
                    f"pkg:pypi/{quote(item['name'], safe='-._')}@{quote(item['version'], safe='-._+')}"
                ),
            }],
        })

    relationships = []
    for key in sorted(inventory):
        for raw_requirement in requirements[key]:
            match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", raw_requirement)
            if not match:
                continue
            dependency = _normalized(match.group(1))
            if dependency in spdx_ids and dependency != key:
                relationships.append({
                    "spdxElementId": spdx_ids[key],
                    "relationshipType": "DEPENDS_ON",
                    "relatedSpdxElement": spdx_ids[dependency],
                })

    canonical_inventory = [
        {"name": item["name"], "version": item["version"]}
        for _, item in sorted(inventory.items())
    ]
    inventory_digest = hashlib.sha256(
        json.dumps(canonical_inventory, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    created = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": document_name,
        "documentNamespace": f"https://outerloop.dev/spdx/{inventory_digest}",
        "creationInfo": {
            "creators": ["Tool: OuterLoop"],
            "created": created,
        },
        "packages": packages,
        "relationships": [
            {
                "spdxElementId": "SPDXRef-DOCUMENT",
                "relationshipType": "DESCRIBES",
                "relatedSpdxElement": package["SPDXID"],
            }
            for package in packages
        ] + sorted(
            relationships,
            key=lambda item: (
                item["spdxElementId"],
                item["relatedSpdxElement"],
            ),
        ),
        "annotations": [{
            "annotationDate": created,
            "annotationType": "OTHER",
            "annotator": "Tool: OuterLoop",
            "comment": (
                "Python distribution inventory only; excludes OS packages, "
                "native libraries, runtime-loaded files, and host components."
            ),
        }],
    }


def _debian_packages(rows: str) -> list[dict]:
    packages = {}
    for row in rows.splitlines():
        status, name, version, arch = row.split("\t")
        if status != "installed":
            continue
        if (not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", name)
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", arch)
                or not version or any(c.isspace() for c in version)):
            raise ValueError("invalid installed dpkg record")
        if (name, arch) in packages:
            raise ValueError(f"duplicate dpkg record: {name}:{arch}")
        purl = f"pkg:deb/debian/{quote(name, safe='')}@{quote(version, safe='')}?arch={arch}"
        suffix = hashlib.sha256(purl.encode()).hexdigest()[:16]
        packages[name, arch] = {
            "name": name, "versionInfo": version, "SPDXID": f"SPDXRef-Deb-{suffix}",
            "downloadLocation": "NOASSERTION", "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION", "licenseDeclared": "NOASSERTION",
            "copyrightText": "NOASSERTION",
            "externalRefs": [{
                "referenceCategory": "PACKAGE-MANAGER", "referenceType": "purl",
                "referenceLocator": purl,
            }],
        }
    if not packages:
        raise ValueError("no installed Debian packages found")
    return [packages[key] for key in sorted(packages)]


def _include_debian(report: dict) -> None:
    result = subprocess.run(
        ["dpkg-query", "-W", r"-f=${db:Status-Status}\t${Package}\t${Version}\t${Architecture}\n"],
        check=True, stdout=subprocess.PIPE, encoding="utf-8", timeout=30,
    )
    packages = _debian_packages(result.stdout)
    report["packages"].extend(packages)
    report["relationships"].extend({
        "spdxElementId": "SPDXRef-DOCUMENT",
        "relationshipType": "DESCRIBES",
        "relatedSpdxElement": package["SPDXID"],
    } for package in packages)
    inventory = json.dumps(report["packages"], sort_keys=True, separators=(",", ":")).encode()
    report["documentNamespace"] = f"https://outerloop.dev/spdx/{hashlib.sha256(inventory).hexdigest()}"
    report["annotations"][0]["comment"] = (
        "Includes installed Python distributions and Debian dpkg packages. "
        "Unmanaged native files and host components are outside this inventory."
    )


def write_python_environment_sbom(
    output_path, *, document_name="OuterLoop Python environment", include_dpkg=False
) -> dict:
    import os
    from pathlib import Path

    output = Path(output_path)
    if output.exists() or output.is_symlink():
        raise FileExistsError("refusing to overwrite existing SBOM")
    report = create_python_environment_sbom(document_name=document_name)
    if include_dpkg:
        _include_debian(report)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(report, handle, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return report


__all__ = ["create_python_environment_sbom", "write_python_environment_sbom"]
