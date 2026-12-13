# External content evolution

OuterLoop's proposal stage generates candidate external assets; it does not update model weights and does not activate content.

## Evidence contract

Evidence is assembled through EvidenceSnapshot's explicit allow-list. Before candidate generation, the frozen manifest must include gold_excluded=true. This is an operator attestation that evaluation gold answers, hidden labels, and protected reference material were not included in the snapshot. The proposal engine verifies every listed file hash and refuses un-attested evidence.

Gold-like path components (for example gold, answer_key, and ground_truth) are rejected as an additional defense. This heuristic is not a substitute for the explicit evidence review.

## Proposal contract

propose_content() accepts a generator callback with the contract. make_inspect_generator() supplies a callback backed by Inspect's model API, using a fresh non-memoized model client per proposal and provider credentials from environment variables.

- Input: one prompt containing the frozen evidence manifest, evidence text, and optional current content.
- Output: one JSON object with rationale and assets.
- Asset fields: asset_id, kind, path, content, applicability.
- Allowed kinds: instructions, skill, knowledge, policy, experience.
- Paths must be relative and safe; duplicate IDs/paths, reserved paths, excessive sizes, and malformed schemas are rejected.

Evidence and current content are explicitly framed as untrusted data. Model output is parsed as data only; scripts and instructions are never executed during proposal generation.

## Approval and activation

The proposal receipt is written with status candidate_not_approved. The caller may register the candidate as an immutable version, run the paired R0/R1 evaluation, and pass its report through the release gate. ContentRegistry.activate() separately requires gate_passed=true and a non-empty human approval record.

The proposal engine never calls activation, release, or deployment APIs. Failed or incomplete campaigns remain candidates and must not be promoted.
