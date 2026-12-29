# Review and verify a release evidence bundle

The three commands cover review preparation, packaging and independent replay. They never activate a candidate, publish a release, or grant a new evaluation budget. Keep the evidence private. Score exports can contain model answers and sensitive metadata.

## 1. Assemble a clean directory

Install the signing extra with `pip install -e ".[signing]"`. Create an empty directory called `evidence` outside any campaign. Use only the following regular files. Extra entries, symlinks and missing inputs fail verification.

| File | Source |
| --- | --- |
| `r0.json`, `r1.json` | Original score exports from the same evaluation task. Preserve the exact bytes. |
| `compare.json` | Current `outerloop compare` output. Older reports that lack input digests and policy must be regenerated from retained inputs. |
| `image-digest.txt`, `outerloop-image.spdx.json` | Image ID and SPDX 2.3 inventory from the same Docker build. Use the CI artifact from the run that produced the image used by the campaign. |
| `baseline.spdx.json`, `sbom-rules.json`, `sbom-review.json` | Optional [offline dependency review](SBOM_REVIEW.md). Supply all three together. Review and verification recompute the report. Incomplete sets, unrepeatable findings and unresolved matches block packaging. Absence of all three means the check was omitted. |
| `campaign-state.json` | Recommended for Docker campaigns. Include the complete state from the same successful run with an explicit model and verified cleanup. |
| `agent-session.json` | Required exactly when the comparison uses an Agent session report. Use the output of `agent-session-check` for a completed session. |
| `audit-manifest.json` | Required exactly when the comparison uses an audit report. Use `audit-manifest --expected` against a separately retained inventory. A newly created inventory alone cannot establish prior verification. |

A Docker image ID is distinct from the digest of the CI download archive. Confirm the origin of both image files before review. Keep the original logs, task definitions and frozen assets in protected storage. The bundle uses the scores and summary records, so it cannot reconstruct raw model responses.

## 2. Run the comparison and prepare review

After an independent safety review passes, supply the safety result and a stable campaign ID. Include the predeclared task thresholds and any required slice or audit arguments. This minimal example uses the default statistical policy.

```bash
outerloop compare --r0 evidence/r0.json --r1 evidence/r1.json \
  --campaign-id trial-01 --safety-passed --output evidence/compare.json
```

Without a previous approval record the command deliberately exits 3. Inspect the reasons. Only the single pending reason `human_approval_missing` permits a new review request. A comparison with an existing approval ID must already pass and the reviewer must confirm that same ID. Any other gate failure stops the workflow.

```bash
outerloop release-review --source evidence --output review.json
```

The command replays the comparison using the recorded policy and byte-identical inputs. It checks the paired rows, slice summaries, adjusted probabilities, gate findings and attached report hashes. Paths recorded in comparisons are for display only. The reviewer must verify that the recorded policy matches the independently agreed protocol.

The generated form has a pending decision. The reviewer inspects the actual files, policy, safety result and candidate. Only after approving should they set `reviewer`, provide a nonempty `approval_record`, set `decision` to `approve` and `safety_passed` to JSON true. Keep every other field unchanged. Any change to a reviewed input requires a fresh review. A declined submission cannot be sealed as approved.

## 3. Seal and verify separately

Use the key management instructions in the README. Store the private key and the independently distributed trusted public key outside all evidence directories.

```bash
outerloop release-pack --source evidence --approval review.json \
  --private-key private/audit.pem --output sealed-trial-01

outerloop release-verify --bundle sealed-trial-01 --campaign-id trial-01 \
  --public-key trusted/audit.pub.pem --trusted-key-sha256 "$TRUSTED_PUBLIC_KEY_SHA256"
```

The packer creates a new directory and signs the exact manifest bytes with Ed25519. The manifest binds every input, including the approval, by SHA-256. Verification checks the pinned key, expected campaign ID, exact file set, digests, recorded approval and deterministic replay. Exit 0 means the requested operation succeeded. Exit 3 reports rejection. The original comparison preserves its original decision, including any pending approval. The separate approval records the later decision.

When a campaign state is supplied, the commands also check the Docker image ID, cleanup status, independent R0/R1 sessions, task and model configuration, paired results, evidence and candidate digests. The manifest exposes the candidate tree and R1 instruction digests. `campaign_bound=False` indicates that the package covers the comparison and submitted inventory only. Do not use an unbound package to identify which candidate ran.

For planned signing-key changes, see [verification with an independently pinned root and generation](KEY_ROTATION.md). Preserve the public-key and rotation checkpoints outside the bundle.

## Trust limits

- A trusted packager signs the retained review record. Authenticate the reviewer and the original review system independently.
- The commands check submitted reports and their internal consistency. They do not rerun a model, regenerate the image inventory, or independently replay an Agent's original tool events.
- Synthetic and MockLLM artifacts remain offline engineering evidence even with a valid signature. Real-provider evaluation, independent replication, operational key management and rollout approval remain separate requirements.
