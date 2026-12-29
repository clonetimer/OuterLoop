# Architecture

OuterLoop separates the evaluator from the content lifecycle.

- Harness adapter: invokes or reads the selected Harness; Inspect AI is the first adapter.
- Evidence layer: accepts explicit allow-listed files only, redacts caller-provided secrets, freezes a manifest, and records hashes.
- Evolution layer: proposes external text assets. Candidate generation cannot alter Harness code, scorer, gold data, or release policy.
- Content registry: stores versioned assets with provenance, applicability, and immutable hashes.
- Verification: compares R0 and R1 per item using Harness-produced scores; no silent re-scoring or cherry-picking.
- Release governance: fails closed on inadequate sample size, regression, missing safety evidence, or missing approval.

The original prototype's evidence snapshot, frozen experience, model relay, isolation contract, fresh-session R1, and row-by-row paired report remain design invariants. This package establishes a normalized public API; prototype-specific campaign policies remain opt-in.
