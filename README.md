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

## Development status

This repository is being bootstrapped from the supplied `outer_loop_evolve.zip` prototype. The implementation is being staged through:

- **P0 — Engineering foundation:** package structure, reproducible install, tests, CI, security baseline.
- **P1 — Harness integration:** real Inspect AI tasks, log ingestion, model-backed R0/R1 runs.
- **P2 — Content evolution:** asset types, provenance, immutable manifests, review and versioning.
- **P3 — Release governance:** paired statistical checks, regression gates, approval, promotion, and rollback.

A passing unit test suite or stubbed adapter is not evidence of a real model-backed evaluation. Real Harness and isolation tests are tracked separately.

## Security

See [SECURITY.md](SECURITY.md). Do not commit API keys, model credentials, private evaluation answers, or unredacted traces.
