# OuterLoop

**External Content Evolution Framework**

OuterLoop is a framework for safely improving model and agent task performance through versioned external content—without changing base-model weights or the evaluation harness implementation.

## Core principles

- Evidence-first: preserve original task inputs, outputs, scores, and provenance.
- Gold-first: evaluation references are frozen and must not leak into candidate generation.
- Paired verification: compare baseline (R0) and updated-content (R1) runs on the same task set.
- Auditability: every candidate content package is versioned, hashed, and traceable.
- Release gates: regressions, safety failures, and insufficient evidence block promotion.
- Rollback: previously approved content versions remain recoverable.

## Scope

Managed content types:

1. Instructions and prompts
2. Skills and procedures
3. External knowledge
4. Policies and tool-use constraints
5. Agent experience and reusable lessons

## Harness integration

The first supported evaluation harness is [Inspect AI](https://inspect.aisi.org.uk/). OuterLoop owns content evolution, evidence handling, comparison, governance, and release decisions; Inspect AI owns task execution and scoring.

## Alpha closeout and Beta preparation R1

The [R1.2 offline acceptance record](docs/R1_2_CLOSEOUT.md) lists the tested revision, portable archive checksum, reproducible checks and outstanding Beta evidence.

Run `outerloop workbench` after installing the package. The [local experiment workbench](docs/WORKBENCH.md) creates synthetic campaigns, permits manual review and rollback within the demo registry, and attaches existing series read-only. The [offline installation check](docs/BETA_ACCEPTANCE.md) exercises a clean base-only wheel.

- Use the [guided rehearsal](docs/WORKBENCH.md) for the four-generation review and six-generation regression exercise. Export a [printable assessment](docs/EVALUATION_REPORT.md) and optional local operator feedback.
- [Rehearse recovery](docs/RESILIENCE.md) with repeated synthetic experiments, competing writers, process interruption and simulated storage failure.
- [Compare matched experiments](docs/EXPERIMENT_COMPARE.md) in the workbench or with `experiment-compare`. Analyze the first generation of each predeclared independent series separately with `experiment-replicate`.
- [Review lesson changes](docs/LESSON_DRAFT.md) by generation. Preview rule conflicts and rendered size, then save a separate draft for review.
- [Check provider settings offline](docs/PROVIDER_PREFLIGHT.md) before model access. Export a configuration in the workbench and run `provider-preflight` on the evaluation host.
- [Check contradictory experience and scope](docs/LESSON_REVIEW.md) with `lesson-review`. The current bilingual policy checks experience sentences separately. Existing v1 drafts retain the original check.
- [Budget the rendered R1 instructions](docs/TOKEN_BUDGET.md) with an operator-supplied local tokenizer and explicit reserves.
- [Compare judges on matched anchor groups](docs/JUDGE_STUDY.md) with `judge-study`. The included three-model fixture is synthetic.
- [Review accumulated experience](docs/EXPERIENCE_REVIEW.md) with `experience-review`. Inspect exact duplicates, changed paths, byte budgets and historical task regressions without editing frozen content.
- [Compose reviewed experience](docs/EXPERIENCE_COMPOSE.md) with `experience-compose`. Select historical versions, protect essential lessons and recheck the final context before R1.
- [Compare generations](docs/SERIES_TRENDS.md) with `series-trends --html`. Enable historical checks before human approval. Try the [six-generation offline example](docs/OFFLINE_HISTORY.md) to see a higher mean and a rejected candidate.
- [Diagnose interrupted sandbox runs](docs/SANDBOX_RECOVERY.md). A Docker result requires verified container cleanup to qualify for R1.
- [Prepare, seal and replay release evidence](docs/RELEASE_EVIDENCE.md) with `release-review`, `release-pack` and `release-verify`. The workflow preserves the separate human decision and never activates content.
- [Review inventory changes](docs/SBOM_REVIEW.md) with `sbom-review` and [verify planned key rotation](docs/KEY_ROTATION.md) with `audit-chain`.

See the [phase tracker](docs/ROADMAP.md#alpha-closeout-and-beta-preparation-r1) for remaining work and real-model exit criteria.

## Development status

The initial public package API is implemented under outerloop/. Its evidence snapshot, typed content assets, paired comparison, fail-closed release gate, and optional Inspect AI log adapter are based on the supplied outer_loop_evolve.zip prototype's evidence-first and R0/R1 invariants. The prototype's original campaign implementation is being preserved as a reference for subsequent migration; the normalized API is not a claim that every prototype runtime feature has been migrated.

Install the development package:

```bash
pip install -e ".[dev]"
pytest
```

Install the optional Inspect integration:

```bash
pip install -e ".[inspect]"
outerloop inspect-log path/to/run.eval --output samples.json
```

The Inspect adapter reads scores from Inspect's public Log File API. It does not parse .eval bytes or silently normalize task-specific score values.

The implementation is being staged through:

- **P0 — Engineering foundation:** package structure, reproducible install, tests, CI, security baseline.
- **P1 — Harness integration:** real Inspect AI tasks, log ingestion, model-backed R0/R1 runs.
- **P2 — Content evolution:** asset types, provenance, immutable manifests, review and versioning.
- **P3 — Release governance:** paired statistical checks, regression gates, approval, promotion, and rollback.

A passing unit test suite or stubbed adapter is not evidence of a real model-backed evaluation. Real Harness and isolation tests are tracked separately.

## Security

See [SECURITY.md](SECURITY.md). Do not commit API keys, model credentials, private evaluation answers, or unredacted traces.


## License

No license has been selected yet. Until a license is added, do not assume that public visibility grants permission to redistribute or reuse the code.


## Compare and release-gate R0/R1

Export each Inspect log without changing its original score:

```bash
outerloop inspect-log path/to/R0.eval --output r0.json
outerloop inspect-log path/to/R1.eval --output r1.json
```

Run the paired comparison and write a complete audit report:

```bash
outerloop compare --r0 r0.json --r1 r1.json --output paired-report.json \
  --campaign-id "campaign-2026-001"
```

The command fails closed by default. To satisfy the non-statistical release prerequisites, supply independently reviewed safety evidence and an explicit human approval record:

```bash
outerloop compare --r0 r0.json --r1 r1.json --output paired-report.json \
  --safety-passed --approval-record "review-ticket-123"
```

The gate checks minimum pairs, optional absolute R1 quality threshold (`--min-r1-mean`), mean delta, paired bootstrap lower confidence bound, regression fraction, critical-task regressions (from Inspect sample metadata `critical: true`), and paired sign-flip permutation significance. The CLI writes the report and exits with code 3 when the gate does not pass.

For iterative candidate generation, use `ContentRegistry.active_content()` to retrieve only hash-verified assets from the currently approved version and pass that mapping as `current_content` to `propose_content()`. Candidate generation does not activate the new version.


## Candidate registration and activation

After a campaign completes, register its frozen experience package as an immutable, inactive version with `ContentRegistry.register_proposal()`. This validates the host-collected proposal receipt and asset hashes. Activation is a separate call requiring a passing release gate and an explicit human approval record. No generated candidate is activated automatically.


## Slice-stratified evaluation

Annotate each exported score row with a stable slice label, either as a top-level field or under Inspect sample `metadata`:

```json
{"item_id":"case-001","score":0.8,"metadata":{"slice":"reasoning","critical":true}}
```

Then compare each slice independently and enable slice-level release criteria:

```bash
outerloop compare --r0 r0.json --r1 r1.json --output paired-report.json \
  --slice-field slice --min-slice-mean-delta 0 \
  --max-slice-regression-fraction 0.10
```

Both arms must contain identical non-empty slice sets and every item must have a label. The gate fails closed if a required slice report is missing or a slice violates the configured threshold.

## Independent campaign replication

For repeated offline or real-model campaigns, first produce one paired report per independent campaign, then aggregate the campaign-level effects:

```bash
outerloop replicate --reports campaign-01.json campaign-02.json campaign-03.json \
  --output replication-report.json --min-campaigns 3 \
  --safety-passed --approval-record "replication-review-123"
```

Each paired report must include a unique `campaign_id` (supply it with `outerloop compare --campaign-id`). Duplicate or missing campaign identities are rejected. Replication statistics treat each campaign—not each item—as the independent unit. The report includes between-campaign dispersion, confidence interval, sign-flip significance, and the fraction of campaigns that regressed. The default gate requires at least three campaigns, no negative campaign, safety evidence, and human approval.


## Evaluation framework: Rubrics, evidence, judges, and Agent traces

The offline evaluation layer now includes:
- **Versioned Rubrics:** canonical SHA-256 identity, normalized criterion weights, exact criterion coverage, evidence prerequisites, and critical criterion minimum-score failures.
- **Claim-level evidence checks:** exact quote/source verification against frozen evidence, with per-source hashes and fail-closed handling of unsupported citations.
- **Multi-judge calibration:** at least three fixed gold anchors per judge, reliability-weighted criterion consensus, spread reporting, and explicit adjudication status.
- **Agent trajectory audits:** tool allow-list, unique call IDs, result presence, credential-key screening, completion evidence pointer, and trajectory hash.

These are independent evaluation dimensions, not a single opaque quality score. Exact quote matching is provenance validation, not semantic entailment; trajectory policy compliance is not task-success proof. See [Evaluation Framework](docs/EVALUATION_FRAMEWORK.md).

Offline CLI examples:

```bash
outerloop evidence-check --input claims-and-evidence.json --output evidence-report.json
outerloop rubric-score --rubric rubric.json --scores scores.json --evidence-report evidence-report.json --output rubric-report.json
outerloop judge-consensus --input judges.json --output judge-report.json
outerloop trajectory-check --input trajectory.json --allowed-tools search read_file write_file --output trajectory-report.json
```


## Historical rubric comparison and multi-turn Agent audits

Rubric score reports now retain a semantic fingerprint as well as the full versioned artifact hash. Historical score comparison is conservative: cross-version comparisons require explicit opt-in and identical semantic fingerprints. Changed scoring semantics are not silently rebased.

```bash
outerloop rubric-compare --left score-v1.json --right score-v2.json \
  --allow-version-equivalence --output comparison.json

outerloop agent-session-check --input session.json \
  --allowed-tools search read_file write_file --output session-audit.json

outerloop compare --r1 r1.json --r0 r0.json --output gate.json \
  --slice-field task_family --required-slices navigation planning recovery \
  --min-slice-pairs 20

# Require a successful multi-turn Agent session audit before promotion
outerloop compare --r1 r1.json --r0 r0.json --output gate.json \
  --agent-session-report session-audit.json --require-agent-session \
  --safety-passed --approval-record "agent-review-2026-01"
```

The multi-turn session audit checks context continuity, tamper-evident turn chaining, tool-call/result pairing, tool policy, error recovery records, and completion evidence. It does not execute tools or claim semantic task success. Required slice coverage and per-slice sample minima prevent an aggregate mean from hiding missing or underpowered evaluation slices. See [Evaluation Framework](docs/EVALUATION_FRAMEWORK.md).


## Judge drift, deterministic task outcomes, and audit packages

The latest offline governance increment adds three additional CLI workflows:

```bash
# Compare current judge scores against the same fixed gold anchors
outerloop judge-drift --input judge-anchors.json --output judge-drift.json

# Verify deterministic task artifacts against trusted expected hashes
outerloop task-outcome-check --input objectives.json \
  --artifacts-dir ./task-output --output outcome.json

# Create and later verify an inventory of a retained audit package
outerloop audit-manifest --artifacts-dir ./audit-package --output ./audit-manifest.json
outerloop audit-manifest --artifacts-dir ./audit-package \
  --expected ./trusted-manifest.json --output ./audit-verification.json
```

For multi-slice paired evaluation, `compare` now supports `--max-slice-adjusted-p-value` to enforce Holm family-wise error correction across the declared slice family. At least two paired observations per slice are required for permutation significance; underpowered slices fail closed when this gate is enabled.

The deterministic artifact checker is intended for tasks with exact expected outputs. It is not a substitute for semantic assessment of open-ended Agent tasks. Hash inventories provide tamper evidence only when compared with a separately retained trusted manifest; they are not signatures or immutable storage.


## Detached Ed25519 signatures for audit artifacts

Install the optional signing dependency:

```bash
pip install -e ".[signing]"
```

Generate a keypair once and retain the private key outside the repository and audit bundle:

```bash
outerloop audit-keygen --private-key ./private/audit-ed25519.pem \
  --public-key ./trusted/audit-ed25519.pub.pem --output key-info.json
```

Sign the exact bytes of a completed audit report:

```bash
outerloop audit-sign --input audit-manifest.json \
  --private-key ./private/audit-ed25519.pem --output audit-manifest.sig.json
```

Verify with a separately trusted public key:

```bash
outerloop audit-verify --input audit-manifest.json \
  --public-key ./trusted/audit-ed25519.pub.pem \
  --signature audit-manifest.sig.json \
  --trusted-key-sha256 <fingerprint-from-key-info.json> \
  --output signature-verification.json
```

The detached envelope binds the artifact SHA-256, public-key fingerprint, algorithm, and Ed25519 signature. Verification requires an independently trusted `--trusted-key-sha256` pin and fails on changed artifact bytes, an untrusted key, or a different public key. The CLI returns exit code 3 when verification fails. Key generation refuses overwrites and creates the private key with owner-only permissions; signing refuses a POSIX private key readable by group or others.

**Trust boundary:** a valid signature proves that the exact bytes were signed by the private key corresponding to the supplied public key. It does not establish who controls that key. Distribute and pin the public-key fingerprint through an independent trusted channel, protect the private key (preferably with managed secret storage or an HSM), and retain signed artifacts in append-only storage. Do not commit private keys.


### Inter-rater agreement diagnostics

For a balanced judge-by-anchor score matrix, estimate ICC(2,1), ICC(2,k), pairwise bias/MAE/RMSE, and a reproducible anchor-bootstrap interval:

```bash
outerloop judge-agreement --input judges.json --output agreement.json \
  --bootstrap-resamples 5000 --confidence 0.95 --seed 17
```

The input JSON contains `anchor_scores` mapping judge IDs to the same fixed anchor IDs and scores. At least three judges and three anchors are required. The output is descriptive reliability evidence, not construct validity or model-effectiveness evidence.


### SPDX SBOM for the built evolution image

The digest-pinned Docker image now embeds an SPDX 2.3 inventory of Python distributions and installed Debian packages in that image. CI extracts and validates this SBOM as part of the Docker job. You can generate an inventory for the current Python environment with:

```bash
outerloop sbom-create --output outerloop-environment.spdx.json
```

The default command inventories installed Python distributions. On Debian, add `--include-dpkg` to include installed packages with architecture-specific identifiers. This mode fails if the package database is unavailable or empty. Unmanaged native files, host components and vulnerability assessment remain outside the inventory.
