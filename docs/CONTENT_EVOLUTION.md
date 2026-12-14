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


## Critical-task annotations

Inspect sample metadata may contain `critical: true`. The paired comparator preserves this marker per item and detects any critical item whose R1 score is lower than its R0 score. The release gate rejects such regressions by default, even when the overall mean score and confidence interval improve. A caller-supplied critical regression count can add findings but cannot override or erase the automatically detected count.


## Running Inspect generation inside Docker

The evolution image installs the optional Inspect AI dependency. The helper make_inspect_evolution_researcher() builds a container command for outerloop.inspect_evolution. Inside the sandbox, Inspect uses a placeholder API key and the REMOTE_PROXY loopback endpoint; the host Unix relay removes the placeholder authorization header and injects the real provider credential from host-only configuration.

The container command reads the verified /evidence snapshot, calls Inspect through the relay, writes exactly one root instruction asset plus typed nested Markdown assets, and places the proposal receipt under metadata/proposal.json. The host then validates ExperienceSpec and creates the completion receipt. The placeholder is not a provider credential and must never be replaced with a real key inside the container.

For OpenAI Responses-compatible APIs, configure RelayConfig with codex=true and the exact upstream model name expected in the request body. For Anthropic Messages APIs, use codex=false. The provider base URL must be an HTTPS origin; the relay forwards only the permitted API path.


## Candidate registration and promotion

After the host has issued the collection receipt and the campaign has completed R1, register the frozen package as an immutable, inactive candidate:

```python
registry = ContentRegistry("content-registry")
candidate_path = registry.register_proposal(campaign_root / "frozen_experience")
```

register_proposal() reads metadata/proposal.json, verifies the candidate-not-approved status, validates all five asset kinds and their paths/hashes, and registers the package under its declared version. Registration does not change active_content().

Only after the paired release gate passes, independent safety evidence is accepted, and a human approval record is supplied should the caller activate the version:

```python
registry.activate(
    version="0.1.0",
    approval="review-ticket-123",
    gate_passed=gate_result.passed,
)
```

The gate result must be produced from the corresponding R0/R1 paired report. Candidate generation, registration, and activation are deliberately separate operations.


## Parent-version lineage for iterative evolution

Each candidate proposal may declare a `parent_version`. The host carries this value into the immutable content manifest when `register_proposal()` is called. A parent must already exist and pass its own integrity verification; self-parenting, missing parents, and lineage cycles are rejected. The manifest therefore records a verifiable ancestry chain without mutating prior versions.

The isolated Inspect evolution command accepts `--parent-version`, and `make_inspect_evolution_researcher(parent_version=...)` forwards the lineage identifier. A child remains an inactive candidate until it independently passes paired evaluation and approval.


## Multi-generation series orchestration

`run_evolution_series()` coordinates sequential campaigns using the active content version as the next candidate's declared parent. Each generation receives a unique campaign root and runs the existing one-shot R0 → evidence freeze → isolated evolution → frozen candidate → fresh R1 flow.

For each generation, the series:
1. Verifies the campaign completed, the host collection receipt exists, and the frozen candidate carries the expected parent version.
2. Evaluates the paired report using a caller-supplied release gate.
3. Registers the candidate as an immutable version, including rejected candidates for audit.
4. Stops immediately if the gate rejects the candidate.
5. Requires a non-empty human approval record before activation.
6. Starts the next generation only after activation succeeds.

A rejected gate, missing approval, or exception stops the series; there is no automatic retry and no later generation receives an unapproved candidate. The complete state and stop reason are persisted in `series-state.json` after every generation. The orchestrator never manufactures safety evidence or approval records.
