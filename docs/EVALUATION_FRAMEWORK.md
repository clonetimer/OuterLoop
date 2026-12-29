# Evaluation framework

This layer is deliberately deterministic and provider-independent. It defines the evaluation contract; an LLM judge may produce ratings, but it cannot change the rubric, evidence corpus, or release gate.

## 1. Versioned rubrics

A rubric has a stable ID, semantic version, ordered criterion IDs, normalized positive weights, optional critical floors, and evidence prerequisites. Its canonical JSON representation is SHA-256 addressed. A score report records the rubric ID, version, and digest so later rubric edits cannot silently rewrite historical evaluations.

```python
from outerloop import Rubric, RubricCriterion, score_rubric

rubric = Rubric(
    rubric_id="general-content",
    version="1.0.0",
    criteria=(
        RubricCriterion("correctness", "Factual correctness", 0.5, critical=True, minimum_score=0.7),
        RubricCriterion("evidence", "Evidence quality", 0.3, evidence_required=True),
        RubricCriterion("clarity", "Clarity and structure", 0.2),
    ),
)
rubric.write("rubric.json")
score = score_rubric(
    rubric,
    {"correctness": 0.9, "evidence": 0.8, "clarity": 1.0},
    evidence_passed=True,
)
```

Weights must sum to one. Every criterion must be present exactly once. An evidence-required rubric cannot be scored as passing without a passing claim-level evidence report. Critical criteria with minimum_score below their floor are returned as critical failures and make the CLI rubric gate reject.

## 2. Claim-level evidence verification

Input contains a frozen evidence mapping and claims with citations:

```json
{
  "evidence": {"spec.md": "The platform stores immutable campaign records."},
  "claims": [{
    "claim_id": "claim-001",
    "citations": [{"source": "spec.md", "quote": "immutable campaign records"}]
  }]
}
```

Citations are checked against exact quote substrings and canonical relative source paths. Missing sources, fabricated quotations, malformed citations, and claims without citations fail closed. The report includes SHA-256 hashes of each evidence source.

**Boundary:** exact-quote matching proves that a cited string exists in the frozen source. It does not prove that the source is authoritative, that the quotation semantically entails the claim, or that the claim is true. Those require a separate semantic/authority review and must not be inferred from this deterministic check.

## 3. Multi-judge calibration

Each judge is calibrated against at least three fixed gold anchors. Calibration reports anchor count, mean absolute error, within-tolerance fraction, and bounded reliability weight. Criterion ratings are aggregated using those weights. The score spread is retained; if it exceeds the configured maximum, the result is marked uncalibrated and needs adjudication rather than silently accepting the average.

Gold anchors are held-out calibration data. They must not be included in candidate-generation evidence or exposed to the evolving agent.

## 4. Agent trajectory evaluation

Trajectory input records task ID, ordered tool calls, arguments, results, and completion evidence. The evaluator checks:
- explicit tool allow-list compliance;
- unique call IDs;
- presence of each tool result;
- forbidden credential-like argument keys;
- completion claims accompanied by a non-empty evidence pointer;
- stable SHA-256 digest of the full trajectory.

It never executes tool calls. This is an execution-trace policy audit, not a semantic measure of whether a tool result was correct or whether the agent achieved the user's intent. Task success remains a separate outcome rubric.

## 5. Offline CLI

```bash
outerloop rubric-score --rubric rubric.json --scores scores.json \
  --evidence-report evidence-report.json --output rubric-report.json

outerloop evidence-check --input claims-and-evidence.json --output evidence-report.json

outerloop judge-consensus --input judges.json --output judge-report.json

outerloop trajectory-check --input trajectory.json \
  --allowed-tools search read_file write_file --output trajectory-report.json
```

The CLI returns exit code 3 for failed evidence checks, uncalibrated judge consensus, policy-violating trajectories, or critical rubric failures. No provider API key is required.

## 6. Statistical and governance boundary

Rubric scores, evidence findings, judge calibration, and trajectory compliance are separate dimensions. Do not collapse them into one unqualified score. Their raw reports and hashes should be retained alongside paired R0/R1 results. P3 release governance can then apply absolute quality, critical-task, safety, slice, and human-approval requirements.

Offline fixtures verify schema, hashing, arithmetic, deterministic aggregation, and fail-closed behavior. They do not establish real-model judge reliability or empirical task quality.


## 7. Historical score comparability across rubric versions

A rubric version string is not evidence that two score sets are comparable. Every score result now carries both:
- `rubric_sha256`: identity of the full versioned rubric artifact;
- `rubric_semantic_sha256`: identity of the scoring semantics, excluding only the version label.

The `rubric-compare` command refuses cross-hash comparison by default. An operator may explicitly allow version equivalence, but the semantic fingerprints must match and criterion IDs must be identical. Changes to criterion descriptions, weights, critical flags, minimum floors, evidence requirements, score bounds, or criterion membership change the semantic fingerprint and block comparison.

```bash
outerloop rubric-compare --left score-v1.json --right score-v2.json \
  --allow-version-equivalence --output comparison.json
```

This is intentionally conservative: no automatic criterion mapping or weight rebasing is inferred. If the rubric semantics changed, create a separately reviewed mapping/re-scoring protocol rather than ranking historical totals as if they shared a scale.

## 8. Multi-turn Agent session audits

The session evaluator extends single-trajectory checks to an ordered conversation trace. Each turn records:
- stable turn index and unique turn ID;
- non-empty user input and assistant response;
- context-before and context-after SHA-256 values, with continuity across adjacent turns;
- previous-turn digest, forming a tamper-evident turn chain;
- ordered tool-call and tool-result events;
- recovery rationale for tool errors;
- terminal status (`completed`, `needs_user_input`, or `failed`);
- session completion claim and evidence pointer.

Tool calls are checked against an explicit allow-list and credential-like argument keys. Tool calls must have exactly one preceding call record and one result record. Error results require a recovery decision (`retry`, `fallback`, `ask_user`, or `stop`) with rationale. The evaluator never executes recorded tools.

```bash
outerloop agent-session-check --input session.json \
  --allowed-tools search read_file write_file --output session-audit.json
```

A compliant trace establishes structural continuity and policy compliance only. It does not establish that the assistant understood the user's intent, that tool outputs were correct, or that the final answer was useful. Those remain outcome-rubric and evidence-review responsibilities.

## 9. Stronger slice coverage gates

Slice-level evaluation can now declare required slice labels and a minimum number of paired observations per slice. A positive overall mean cannot compensate for an absent required slice or an underpowered slice.

```bash
outerloop compare --r1 r1.json --r0 r0.json --output gate.json \
  --slice-field task_family --required-slices navigation planning recovery \
  --min-slice-pairs 20 --min-slice-mean-delta 0 \
  --max-slice-regression-fraction 0.10
```

Required slice names are assertions supplied by the evaluation plan; they are not inferred from the observed data. Missing required slices fail closed.

## 10. New deterministic acceptance boundary

The offline suite covers version-only rubric changes, semantic rubric changes, historical score provenance, multi-turn context continuity, turn-chain tampering, tool error recovery, secret/tool allow-list violations, missing required slices, and per-slice sample-size gates. These checks validate the evaluation machinery. They do not replace a human-reviewed rubric migration or a real-model repeated campaign.


### Release-gate integration

For Agent tasks, a structurally compliant session audit can be made a mandatory paired-campaign gate prerequisite:

```bash
outerloop agent-session-check --input session.json \
  --allowed-tools search read_file write_file --output session-audit.json

outerloop compare --r1 r1.json --r0 r0.json --output gate.json \
  --agent-session-report session-audit.json --require-agent-session \
  --safety-passed --approval-record "agent-review-2026-01"
```

When required, a missing session report or a report with `session_compliant: false` blocks promotion. The paired report records the session audit path, compliance result, and SHA-256 of the supplied report bytes. This hash provides artifact identity/tamper detection when compared with a retained copy; it is not a digital signature or proof of who authored the report.

### Integrity limitation for rubric semantic fingerprints

The score report embeds the canonical semantic payload and its SHA-256 so cross-version comparison can recompute and verify the fingerprint rather than trusting a bare hash field. SHA-256 detects accidental or post-hoc changes relative to a retained report, but does not authenticate the report producer. For high-assurance historical comparisons, preserve the original score report and rubric artifact in immutable or signed storage. Semantic equivalence means identical rubric definition, not that the scoring process itself was unbiased.


## 11. Rubric artifact schema migration

Rubric artifacts now write schema version 2 because critical criterion minimum floors became part of the canonical definition. The reader continues to accept schema version 1 by reconstructing the original v1 canonical payload (without the new field) and verifying its original SHA-256 before returning the normalized in-memory rubric. Rewriting a verified v1 artifact emits schema version 2. Unknown schema versions and hash mismatches are rejected.

This preserves historical rubric files without silently treating the new v2 hash as if it were the old v1 hash.


## 12. Judge drift, task outcome, and audit inventory

### Judge drift

A fixed, unchanged gold-anchor set can be scored at baseline and again at a later point. The drift report records per-anchor errors, aggregate bias shift, and change in MAE. It is a deterministic comparison of supplied ratings; it does not explain why a judge drifted or establish inter-rater validity.

```bash
outerloop judge-drift --input judge-anchors.json --output judge-drift.json \
  --max-bias-shift 0.10 --max-mae-increase 0.05
```

### Task outcome

For deterministic tasks, a trusted Harness objective manifest can map required artifact-relative paths to expected SHA-256 values. The checker reads actual artifact bytes from a designated directory, rejects path traversal and symlink traversal, and reports per-objective completion. This is deliberately not used as a universal semantic-success metric for open-ended tasks.

```bash
outerloop task-outcome-check --input objectives.json \
  --artifacts-dir ./task-output --output outcome.json
```

### Audit inventory

`audit-manifest` hashes every regular file below an artifact directory using canonical relative paths. A later verification run compares against a previously retained manifest. The manifest output must be outside the inventoried directory to avoid self-reference. SHA-256 detects byte changes relative to the retained manifest; it is not a signature or immutable storage by itself.

```bash
outerloop audit-manifest --artifacts-dir ./audit-package --output ./audit-manifest.json
outerloop audit-manifest --artifacts-dir ./audit-package \
  --expected ./trusted-manifest.json --output ./audit-verification.json
```

### Multiple slice hypotheses

When comparing multiple predeclared slices, the paired compare report includes Holm-adjusted permutation p-values. A configured `--max-slice-adjusted-p-value` adds a fail-closed release threshold. This controls family-wise error across the supplied slice family; it does not correct post-hoc selection of slices or replace pre-registration.

```bash
outerloop compare --r1 r1.json --r0 r0.json --output paired.json \
  --slice-field task_family --required-slices reasoning planning recovery \
  --min-slice-pairs 20 --max-slice-adjusted-p-value 0.05
```


### Audit inventory as a release prerequisite

The paired compare gate can require a verified audit-manifest report. The CLI records the report path, SHA-256 of the report bytes, and verification boolean in the paired gate artifact. This ties the release decision to a specific retained inventory report. It does not itself make the inventory immutable; store the report and its source artifacts in access-controlled, append-only or signed storage for stronger provenance.

```bash
outerloop compare --r1 r1.json --r0 r0.json --output release-gate.json \
  --audit-manifest-report audit-verification.json --require-audit-manifest \
  --safety-passed --approval-record "release-review-2026-001"
```


## 13. Detached audit signatures

Audit manifests and release-gate reports can be signed with Ed25519 using the optional `signing` extra. The signature is detached and covers exact artifact bytes, so reformatting or editing the report invalidates the signature. Verification checks both the fingerprint recorded in the envelope and a separately supplied `--trusted-key-sha256` pin. The CLI refuses to treat an arbitrary self-supplied public key as trusted.

```bash
pip install -e ".[signing]"
outerloop audit-keygen --private-key private/audit.pem --public-key trusted/audit.pub.pem --output key-info.json
outerloop audit-sign --input release-gate.json --private-key private/audit.pem --output release-gate.sig.json
outerloop audit-verify --input release-gate.json --public-key trusted/audit.pub.pem \
  --signature release-gate.sig.json --trusted-key-sha256 <trusted-fingerprint> \
  --output verification.json
```

The verification result is a cryptographic integrity result, not a real-world identity assertion. The public-key fingerprint must be trusted independently; private keys must be protected and never committed to source control. A signed report still needs append-only retention and a separately approved release decision.


## 14. Inter-rater absolute-agreement diagnostics

The `judge-agreement` command estimates two-way random-effects absolute-agreement ICC(2,1) for a single judge and ICC(2,k) for the average of the panel. Input must contain a complete balanced matrix: at least three judges, at least three fixed anchors, identical anchor IDs, and finite scores in [0,1]. The report also includes pairwise bias, MAE, RMSE, and an optional seeded percentile bootstrap interval that resamples anchors.

```bash
outerloop judge-agreement --input judges.json --output agreement.json \
  --bootstrap-resamples 5000 --confidence 0.95 --seed 17
```

ICC is a descriptive absolute-agreement reliability statistic for the supplied panel. It is not construct validity, causal diagnosis, or evidence of model quality. Interpret confidence intervals cautiously when the anchor set is small; anchors should be predeclared and representative of the intended task population. This metric is supplementary to, not a replacement for, per-criterion adjudication and the original paired R0/R1 outcome gate.


## 15. SPDX software inventory

`outerloop sbom-create --output environment.spdx.json` inventories installed Python distributions. The Docker build adds `--include-dpkg` for Debian packages, including architecture and version. CI extracts the inventory by image ID and checks that both package families are present. Unmanaged native libraries and host components remain outside its scope. Vulnerability analysis is separate.

## 16. Alpha closeout R1

See the [judge study](JUDGE_STUDY.md) for matched anchor groups and the [experience review](EXPERIENCE_REVIEW.md) for cross-generation task retention. Signed [release evidence](RELEASE_EVIDENCE.md) binds an explicit human review to exact comparison inputs. Inspect the policy before trusting a replay. Statistical quality, trace integrity, review identity and production readiness require separate evidence.
