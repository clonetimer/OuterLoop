# OuterLoop Four-Phase Roadmap

## P0 — Engineering foundation

- Import and audit the supplied `outer_loop_evolve.zip` prototype.
- Remove virtual environments, caches, generated credentials, and machine-specific artifacts.
- Standardize package metadata, CLI entry points, optional dependencies, and supported Python versions.
- Establish unit tests, lint/type checks, CI, security policy, and reproducible build.
- Preserve original Gold-first, evidence snapshot, per-item audit, and R0/R1 paired-verification semantics.

**Exit criteria:** clean installation in CI, reproducible wheel, full test suite, no secrets or local runtime artifacts in Git.

## P1 — Inspect AI integration

- Implement a supported Inspect AI adapter using public task, solver, scorer, and log APIs.
- Keep task execution and scoring owned by Inspect AI.
- Ingest original per-sample scores and metadata without silently rescoring.
- Run real model-backed R0 and R1 experiments using identical frozen task definitions.
- Record model/provider, sampling configuration, prompt/content revision, task revision, and run provenance.

**Exit criteria:** at least one reproducible real-model paired campaign; no gold leakage; raw Inspect logs and per-item comparison are auditable.

## P2 — External content evolution

- Support Instructions, Skills, Knowledge, Policies, and Agent Experience as versioned assets.
- Validate schema, provenance, scope, applicability, and integrity before registration.
- Maintain immutable manifests and SHA-256 hashes.
- Separate candidate generation, review, approval, and activation.
- Add isolation-backed evolution execution and explicit capability/resource boundaries.

**Exit criteria:** a candidate can be generated, audited, frozen, compared, approved, activated, and reverted without changing model weights or Harness code.

## P3 — Release governance and productization

- Add paired statistical summaries and minimum sample-size requirements.
- Gate on absolute quality, regression rate, critical-task non-regression, and safety constraints.
- Add human approval, staged promotion, rollback, and release records.
- Provide CLI workflows, examples, operator documentation, and release artifacts.
- Run repeated campaigns to estimate variance and detect unstable gains.

**Exit criteria:** end-to-end repeatable campaign with evidence-backed promotion or rejection, auditable release manifest, and tested rollback.

## Non-negotiable rules

1. Evaluation gold data is never exposed to candidate generation.
2. Historical raw scores and logs are immutable.
3. Missing evidence is not treated as a pass.
4. A stubbed adapter is not a real Harness integration test.
5. Candidate content cannot alter the evaluator, Harness implementation, or release gate.
6. Production promotion is blocked on unresolved safety or critical regression findings.


## Alpha closeout and Beta preparation R1

The [R1.2 offline workbench](R1_2_CLOSEOUT.md) passed its engineering checks. The empirical exit criteria above remain open while provider access is unavailable. Production rollout requires separate approval.

| Plan | Available offline | Remaining verification or work |
| --- | --- | --- |
| P1-01/02 | [Matched judge study](JUDGE_STUDY.md) with grouped agreement, reference bias and paired absolute errors | Collect independent real ratings on a predeclared protocol |
| P1-03/04/05 | Stronger input checks for ambiguous critical flags, slice labels, scores and scorer changes | Semantic support assessment, live provider compatibility and real R0/R1 |
| P2-01/02 | [Failure and cleanup](SANDBOX_RECOVERY.md) with bounded output, termination, verified cleanup, a four-PID Docker probe and [workbench interruption and storage checks](RESILIENCE.md) | Physical host-loss recovery, persistent storage faults and sustained resource stress |
| P2-03/04/05 | [Review](EXPERIENCE_REVIEW.md), [versioned sentence checks and isolated drafts](LESSON_DRAFT.md), [candidate preparation](EXPERIENCE_COMPOSE.md), R1 byte limits, [pre-R1 instruction checks](LESSON_REVIEW.md), [tokenizer budgets](TOKEN_BUDGET.md) and optional [historical protection](SERIES_TRENDS.md) | Unlisted semantic conflicts, provider accounting and transfer to unseen tasks |
| P2-06 | [Six synthetic generations](OFFLINE_HISTORY.md) with an intentional critical regression | Repeated real multi-generation evaluation |
| P3-01 | [Signed evidence bundles](RELEASE_EVIDENCE.md) with matched inputs, policy replay, explicit approval and optional Docker campaign binding | Independent custody and a real approved rollout rehearsal |
| P3-02/03 | [Offline dependency review](SBOM_REVIEW.md) for PyPI and Debian, signed replay and [planned signing-key rotation](KEY_ROTATION.md) | Independent vulnerability feeds, unmanaged native files, image attestation, key custody and emergency revocation |
| P3-04/05/06 | [Guided workbench](WORKBENCH.md) with background runs, synthetic review, rollback, [static assessment](EVALUATION_REPORT.md), trace export, [matched comparison and replication protocol checks](EXPERIMENT_COMPARE.md), [offline provider checks](PROVIDER_PREFLIGHT.md) and [clean wheel acceptance](BETA_ACCEPTANCE.md) | Independent real campaigns, operator acceptance and real-provider qualification |

The R1.2 workbench replays local approvals, rollbacks and pending drafts before suggesting an action. The guided exercise pairs generation four with generation six. The new rule set checks each experience sentence against eight rule families and retains v1 for old records. Unknown statements and ambiguous negations require review. The [operator checklist](WORKBENCH.md) includes a feedback export kept separate from verified events.

Next offline, review unmapped clauses and conditionals on independently authored cases, check usability with operators and rehearse recovery on an independent host. Once a provider is available, check actual context usage, run matched R0/R1 and repeat with a frozen protocol. Sequential synthetic scores do not count as independent repetitions.

## Earlier implementation snapshot

This snapshot is intentionally separate from the phase exit criteria above.

- P0: package metadata, CLI, Python 3.10–3.13 CI, lint, tests, wheel build, and prototype migration ledger are implemented. ExperienceSpec structure/freeze, relay request guards, and isolation contract checks have been ported. The supplied prototype's 17 tests passed locally, but full source/test migration remains open.
- P1: Inspect public Log File API ingestion, external system-instruction injection, fresh-session paired execution, per-item score preservation, task/scorer fingerprint checks, and Inspect-native R0/R1 callbacks for the one-shot campaign state machine are implemented. Canonical SHA-256 versioned Rubrics, exact-quote claim evidence checks, critical criterion floors, and deterministic rubric CLI scoring are now implemented. Multi-judge calibration uses at least three fixed gold anchors and reports weighted consensus and disagreement for adjudication. The campaign can use make_docker_researcher() to run evolution in Docker through the host Unix-socket relay, then receive a host-issued completion receipt. CI executes both the isolated Inspect paired smoke and the full Inspect MockLLM R0 → evidence → freeze → fresh R1 path. Offline Inspect MockLLM campaigns now also verify matching model/run configuration provenance and distinct R1 instruction hashes. Slice-stratified pairing and per-slice regression gates are implemented. No real external-model quality campaign has been run; this remains an explicit P1 exit criterion rather than a blocker for offline engineering.
- P2: typed five-kind assets, evidence-gated candidate proposal generation through Inspect's model API, hash-verified active content retrieval, immutable version registration, approval-gated activation, history, rollback, Docker researcher wiring, host-side Unix relay, and in-container loopback bridge are implemented. Digest-pinned Docker CI verifies no-network, non-root, read-only evidence/root filesystem, dropped capabilities, no GPU, host-only provider credentials, and tool allow-list. Parent-version lineage is recorded in immutable manifests; parent existence and integrity are checked, and cycles/self-parenting are rejected. A sequential multi-generation orchestrator now launches one isolated campaign per generation, verifies parent lineage, registers candidates immutably, stops on gate rejection, and requires human approval before activation. Production image signing/SBOM and adversarial escape testing remain open.
- P2: Agent trajectory audits now check explicit tool allow-lists, unique call IDs, missing tool results, credential-like argument keys, completion evidence pointers, and stable trace hashes. They inspect traces without executing tools.
- P3: fail-closed gate checks minimum pair count, optional absolute R1 score, mean delta, paired bootstrap confidence lower bound, regression fraction, critical-task regressions derived from Inspect sample metadata, paired sign-flip permutation significance, safety result, and human approval. Rubric/evidence/judge/trajectory CLI reports provide separate auditable dimensions; they are not collapsed into an opaque score. The CLI exports Inspect logs, runs paired comparison, writes an auditable gate report, and returns a non-zero status on rejection. Independent campaign-level replication statistics, bootstrap confidence intervals, sign-flip significance, negative-campaign fraction, and a replication CLI gate are implemented and tested with deterministic synthetic reports. Repeated real campaigns and production rollout remain open.

Latest full CI evidence is linked from the repository Actions tab. Do not interpret a passing CI matrix as evidence of real-model quality improvement or production isolation.


- Campaign completion is host-attested: the sandbox must exit zero without timeout, use a digest-pinned image, produce an ExperienceSpec-valid package, and consume the exact frozen evidence tree before the host writes collection.json and grants R1.
- Relay socket and output mounts use owner/group-only permissions; the container runs as UID 65534 with the host output group, rather than exposing the model socket to all local users.


## Offline-first development policy (no provider credentials available)

- P1 engineering continues with Inspect MockLLM, fixed task/scorer fingerprints, deterministic score fixtures, and local Inspect logs. Preserve model/provider and sampling provenance even when the provider is a mock.
- P2 engineering continues with deterministic local mock upstreams through the same host relay and Docker execution path. Candidate generation, lineage, registration, integrity, rollback, and isolation contracts remain testable offline.
- P3 engineering continues with fixed synthetic paired score sets, stratified slices, seeded bootstrap/permutation tests, and independent campaign replication fixtures. Synthetic results validate statistical implementation only; they do not establish model quality.
- The P1 real-model paired campaign, real-model multi-generation quality assessment, and empirical production promotion remain blocked until real provider access is available. Do not weaken those phase exit criteria or describe offline CI as model-effectiveness evidence.


## Offline evaluation framework increment (2026-12-13)

- P1: `outerloop/rubric.py`, `outerloop/evidence_review.py`, and `outerloop/judges.py` add deterministic rubric scoring, source-bound quote verification, and gold-anchor calibrated judge aggregation. Evidence-required criteria need a passing evidence report; critical rubric floors produce explicit failures.
- P2: `outerloop/trajectory.py` adds tool-trace policy auditing without executing tools.
- P3: CLI subcommands `rubric-score`, `evidence-check`, `judge-consensus`, and `trajectory-check` write machine-readable reports and return exit code 3 on rejection. Documentation defines what these deterministic checks do and do not prove.
- No provider credentials are needed. Offline CI validates implementation contracts only; semantic entailment, real judge reliability, and real-model quality remain unverified until appropriate human-reviewed or provider-backed evaluation is available.


## P1–P3 continuation increment (2026-12-13)

This increment strengthens offline evaluation governance without changing the real-model exit criteria above.

- **P1 — Historical score comparability:** score results now include a semantic rubric fingerprint in addition to the full versioned rubric hash. The rubric compatibility API classifies identical, version-label-only, and semantically changed rubrics. Historical score comparison is opt-in across version hashes and only allowed when semantic fingerprints and criterion sets match. No automatic score rebasing or criterion mapping is performed.
- **P2 — Multi-turn Agent session audit:** `outerloop/agent_session.py` verifies ordered turns, stable turn IDs/indexes, context hash continuity, previous-turn hash chaining, tool call/result pairing, tool allow-lists, credential-like argument keys, recovery records for tool errors, terminal state, and completion evidence. It inspects traces without executing tools and does not claim semantic task success.
- **P3 — Stronger slice governance:** release policy can declare required slice labels and a minimum paired sample count per slice. Missing required slices and underpowered slices block promotion even when aggregate performance is positive.
- **CLI:** `rubric-compare` and `agent-session-check` expose the new audits. `compare` accepts `--required-slices` and `--min-slice-pairs`.
- **Offline verification:** deterministic tests cover rubric version-only versus semantic changes, multi-turn context and turn-chain tampering, tool error recovery, required slice presence, and slice sample-size minima.
- **Remaining boundary:** real-provider R0/R1 and repeated real-model campaigns are still required for the original P1/P3 empirical exit criteria. Offline CI does not certify model quality or semantic task success.


- **P3 — Agent release integration:** `compare` can now require a compliant Agent session audit report. Missing or non-compliant session evidence blocks promotion; the paired report records the supplied audit artifact hash and compliance status. The hash is an identity/tamper check against a retained artifact, not a signature or authorship proof.
- **Rubric report integrity:** score reports embed canonical rubric semantics as well as a recomputable semantic SHA-256. Cross-version comparison verifies the embedded payload and requires explicit operator opt-in; immutable/signed storage remains necessary for authenticity.


- **P1 — Rubric schema compatibility:** canonical rubric writes use schema v2 to include critical minimum floors; v1 artifacts remain readable only after their original v1 canonical SHA-256 is verified, and are upgraded on rewrite.
- **P3 — Release gate linkage:** the paired compare gate can require a compliant Agent session audit; the report retains the audit artifact path, SHA-256, and compliance result. The artifact hash is not a digital signature.


## P1–P3 governance hardening increment (2026-12-13)

- **P1 — Judge drift:** fixed-gold anchor comparison reports per-anchor error, aggregate bias shift, and MAE increase, with configurable fail/pass thresholds. It does not claim causal diagnosis of drift.
- **P2 — Task outcome:** deterministic artifact objectives are checked against trusted expected SHA-256 values using actual bytes read from a designated output directory. Canonical relative paths and symlink/path traversal are rejected. This is limited to deterministic artifact tasks and is not an open-ended semantic-success evaluator.
- **P3 — Audit inventory:** audit-manifest creates or verifies a content-addressed inventory of regular files; its output must be outside the inventoried directory. A hash manifest is not itself immutable storage or a signature.
- **P3 — Multiple slice testing:** paired compare emits Holm-adjusted permutation p-values for the supplied slice family and can enforce a maximum adjusted p-value gate. Slice families still need to be predeclared.
- The above workflows have deterministic offline tests and do not require a live model provider.

- **P3 — Audit gate integration:** the paired release gate can require a verified audit-manifest report; the report path, report-byte hash, and verification result are retained in the gate artifact. Stronger authenticity still requires signed or append-only storage.


## P1–P2 fail-closed and registry hardening (2026-12-13)

- **P1 — Empty evidence evaluations:** claim-level evidence verification rejects an empty claim set. An empty input can no longer produce a vacuous all-pass report.
- **P1 — Judge anchor comparability:** judge calibration requires a non-empty judge set, at least three fixed gold anchors, and exactly identical anchor-ID coverage for every judge. Empty consensus inputs are rejected rather than returning an empty successful result.
- **P2 — Registry control-file safety:** registry initialization and activation reject symlinked control directories/files. Activation history is opened with O_NOFOLLOW where supported, appended with explicit flush/fsync, and cannot silently follow a pre-existing symlink.
- **Regression coverage:** new tests cover empty evidence claims, fixed-anchor coverage mismatch, empty judge consensus, symlinked active pointer/history, and ordinary valid evaluation paths.
- **Verification boundary:** these changes harden local fail-closed behavior; they do not replace signed/append-only remote audit storage or adversarial container escape testing.


## P2 sandbox resource and writable-mount hardening (2026-12-14)

- Resource budgets now reject non-finite CPU values, booleans masquerading as integers, and values outside explicit bounds: timeout 1–86400 seconds, CPU 0–64, memory 64 MiB–256 GiB, and PIDs 1–4096.
- Writable `/tmp` and `/workspace` tmpfs mounts now explicitly use `noexec,nosuid,nodev`; core dumps are disabled and the file-descriptor limit is bounded.
- Docker + Unix relay smoke now inspects the container mount table and fails unless both writable tmpfs mounts carry all three restrictions.
- Regression tests cover NaN/infinite CPU, excessive CPU/PID/memory, undersized memory, malformed memory, boolean limits, and valid bounded configurations.
- These checks strengthen the Docker launch contract; CI still cannot prove resistance to kernel/runtime zero-days or all container escape techniques.


## P1–P3 reliability increment (2026-12-14)

- **P1 — Judge consensus integrity:** calibration records are validated before weighted aggregation; forged/non-finite weights and invalid anchor IDs are rejected. Consensus no longer trusts caller-constructed calibration records merely because their dataclass shape matches.
- **P2 — Sandbox resource bounds:** CPU, memory, PID, and timeout inputs are finite and explicitly bounded before Docker invocation. Writable `/tmp` and `/workspace` mounts use `noexec,nosuid,nodev`; core dumps and unbounded file-descriptor growth are constrained. The Docker relay smoke verifies the actual mount flags from inside the container.
- **P3 — Audit inventory root hash:** audit-manifest now emits a canonical root SHA-256 over the sorted path-to-file-digest map, in addition to individual file hashes. Re-verification of a CLI report checks both the inventory and its root digest; legacy raw path-to-hash maps remain accepted.
- **Regression coverage:** added fixed-anchor/calibration tamper tests, bounded resource input cases, and audit-root-digest tampering checks.
- **Verification boundary:** CI can verify the configured Docker flags and deterministic audit behavior, but cannot certify host-kernel isolation, runtime zero-day resistance, real-model gains, or signature authenticity.


## P3 signed audit provenance increment (2026-12-14)

- Added optional Ed25519 signing via the `signing` extra, keeping the base package provider-independent and free of mandatory cryptography dependencies.
- `audit-keygen` creates PEM keypairs without overwriting existing files and writes the private key with owner-only permissions.
- `audit-sign` signs exact artifact bytes into a detached envelope containing algorithm, artifact SHA-256, public-key fingerprint, and base64 signature.
- `audit-verify` verifies the exact bytes and key fingerprint; tampered artifacts, wrong public keys, and malformed signatures fail with exit code 3.
- Signing rejects symlinked artifact/key paths, signature overwrite, and POSIX private keys accessible by group or others.
- CI installs the optional signing extra in the Python test matrix; unit and CLI tests cover round-trip, tampering, wrong-key rejection, key overwrite, file modes, and CLI exit behavior.
- Trust boundary: the signature authenticates possession of the matching private key, not a real-world identity. Public-key fingerprints still require independent trust distribution; key custody and append-only artifact retention remain operational responsibilities.


## P1–P3 evaluation and supply-chain increment (2026-12-14)

- **P1 — Inter-rater reliability:** added balanced-panel ICC(2,1) and ICC(2,k) absolute-agreement estimates, pairwise judge bias/MAE/RMSE, and deterministic anchor-bootstrap intervals. Requires at least three judges and three identical fixed anchors; results are explicitly descriptive and do not establish construct validity.
- **P2 — Effective sandbox resource verification:** Docker smoke now checks the effective cgroup-v2 CPU, memory, and PID ceilings from inside the container, in addition to non-root, no-network, read-only evidence/root, and noexec/nosuid/nodev mount checks.
- **P3 — Trusted signing-key pinning:** `audit-verify` now requires an independently trusted public-key SHA-256 fingerprint. A valid signature from an arbitrary caller-supplied key is not accepted by the CLI unless that key matches the trusted fingerprint.
- **P3 — SPDX inventory:** added `sbom-create` for installed Python distributions; the digest-pinned evolution image embeds an SPDX 2.3 inventory and CI extracts and validates it. Scope is Python distributions only, not OS/native components or a vulnerability scan.
- **Verification boundary:** these checks improve reliability and software inventory provenance; real-provider model campaigns, independently operated key custody, complete OS/native SBOM coverage, and production image attestations remain open.
