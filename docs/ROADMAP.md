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
