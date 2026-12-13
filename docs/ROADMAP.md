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


## Current implementation snapshot

This snapshot is intentionally separate from the phase exit criteria above.

- P0: package metadata, CLI, Python 3.10–3.13 CI, lint, tests, wheel build, and prototype migration ledger are implemented. ExperienceSpec structure/freeze, relay request guards, and isolation contract checks have been ported. The supplied prototype's 17 tests passed locally, but full source/test migration remains open.
- P1: Inspect public Log File API import, external system-instruction solver injection, fresh-session paired execution, and one-shot R0 → evidence → collection gate → freeze → fresh R1 orchestration are implemented. CI executes Inspect MockLLM smoke and paired campaigns. No real model-backed paired campaign has been run.
- P2: typed five-kind assets, evidence-gated candidate proposal generation through Inspect's model API, integrity manifests, immutable version registration, approved activation, activation history, and rollback pointer are implemented. Full source runtime, model relay, and production container isolation remain open.
- P3: fail-closed gate checks minimum pair count, mean delta, paired bootstrap confidence lower bound, regression fraction, critical regressions, safety result, and human approval. Repeated real campaigns and production rollout remain open.

Latest full CI evidence is linked from the repository Actions tab. Do not interpret a passing CI matrix as evidence of real-model quality improvement or production isolation.


- Campaign completion is host-attested: the sandbox must exit zero without timeout, the output must pass ExperienceSpec, and the host verifies the exact evidence tree before writing collection.json and granting R1.
