# Offline dependency review

Use `outerloop sbom-review` to compare two OuterLoop SPDX 2.3 inventories and check every package in the candidate against an independently maintained list of exact package URLs (purls). This works without a model or network access. Keep the original manifests and verify their association with the intended images before review.

## Prepare a policy

Save an approved JSON policy as `evidence/sbom-rules.json`. These fictional entries illustrate the format.

```json
{
  "schema_version": 1,
  "policy_id": "example-2026-01",
  "rules": [
    {
      "id": "R1",
      "action": "block",
      "purl": "pkg:pypi/demo-lib@1.0",
      "reason": "Example build withdrawn from internal distribution"
    },
    {
      "id": "R2",
      "action": "review",
      "purl": "pkg:deb/debian/libdemo%2B%2B@2%3A3%2B4?arch=amd64",
      "reason": "Example architecture change requires maintainer review"
    }
  ]
}
```

Use the `externalRefs` locator emitted by `outerloop sbom-create`. The Debian example represents `libdemo++` version `2:3+4` on `amd64`. For a Python-only inventory use a Python-only policy. Policies require a nonempty ID, at least one rule, a unique ID and reason for each rule, and at most one action per target. Neither ranges nor wildcards are supported.

## Compare the inventories

Save the trusted prior inventory as `evidence/baseline.spdx.json`. Keep the candidate inventory under its original CI filename. Generate inventories on comparable systems if the CI artifacts are unavailable. Use `sbom-create --include-dpkg` on Debian to include installed Debian packages.

```bash
outerloop sbom-review \
  --baseline evidence/baseline.spdx.json \
  --candidate evidence/outerloop-image.spdx.json \
  --rules evidence/sbom-rules.json \
  --output evidence/sbom-review.json
```

For example, if both inventories contain PyPI `Demo_lib` version `1.0` and Debian `libdemo++` version `2:3+4` on `amd64`, both rules match, even when the packages are unchanged. The decision is `block` and the report contains both matches.

| Decision | CLI exit | Interpretation |
| --- | ---: | --- |
| `block` | 3 | At least one blocked package matched, or the candidate lacks a package family present in the baseline or policy. |
| `review` | 3 | One or more rules require human review and no blocking condition took precedence. |
| `no_listed_match` | 0 | The declared package families were present and no supplied rule matched. Vulnerability status remains unknown. |

Missing or malformed input, empty inventories, duplicate identities, conflicting package fields, unsupported purls and existing output paths also return 3. Only a newly created report records the decision. The checker expects exactly one package-manager purl per package, following the OuterLoop inventory format.

## Interpret and retain the report

- `input_sha256` records SHA-256 over each input's exact bytes. The report includes the policy ID, counts per package family, missing scopes, changes and matched rules.
- PyPI names compare case-insensitively with runs of dots, underscores and hyphens mapped to one hyphen. Versions match literally. The checker does not order versions or infer equivalence between versions such as `1.0` and `1.0.0`.
- Debian identities include architecture. A version change on the same architecture appears in `version_changes`. A change of architecture appears as a removal and addition, with the old and new architecture sets in `architecture_changes`.
- Family presence cannot prove completeness of any inventory. Review additions, removals and architecture changes manually. No public vulnerability database is queried, no previously unknown risks are discovered, and this check alone cannot authorize promotion.
- To include the review in [signed release evidence](RELEASE_EVIDENCE.md), retain all three additional files alongside the candidate inventory. Release review recomputes the report from the supplied bytes and rejects incomplete, inconsistent or unresolved reviews. Verify that the supplied rules match the independently authorized policy before approving.
