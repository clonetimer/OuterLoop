# Campaign orchestration

run_campaign() ports the one-shot campaign state machine. The callback boundary keeps task-specific evidence selection and model execution outside the shared core.

## Required callback contracts

- r0_runner(session_id, output_dir) returns an object with items (per-item rows containing item_id and score) and optional log_path.
- evidence_builder(source_run, evidence_dir, r0_result) creates a frozen EvidenceSnapshot. It must call freeze(..., gold_excluded=true); the orchestrator re-opens the snapshot, verifies every file hash and allow-list entry, and records the tree digest.
- researcher(evidence_dir, experience_dir) runs the evolution sandbox and returns SandboxResult. The untrusted container writes only the experience package; the host writes collection.json after a zero exit code, no timeout, a valid ExperienceSpec, and a matching evidence tree hash.
- r1_runner(session_id, frozen_experience_dir, output_dir) executes the same task/scorer configuration in a fresh session. It receives only the frozen experience directory, not the R0 workspace or source checkpoint.

## State transitions

created -> r0_complete -> evidence_frozen -> collection_complete -> experience_frozen -> r1_complete -> paired_verified

A missing or incomplete collection receipt blocks freezing and R1. Any exception records a failed state and stops the campaign. The campaign root is single-use; run_campaign refuses to reuse an existing root, so interrupted or failed campaigns do not silently receive another evolution budget.

R0 and R1 results are compared by exact item_id pairing. The campaign never re-scores, chooses a better retry, or omits an item. Raw Inspect logs remain in their arm directories; campaign-state.json stores run identity and counts rather than full model responses.

The collection receipt is deliberately outside the experience package. This resolves a structural inconsistency in the supplied prototype: its demo placed the receipt in the package root, while ExperienceSpec requires exactly one root instruction file and rejects other root files.


## Inspect-native runner integration

make_inspect_runners() supplies the R0/R1 callbacks directly to run_campaign(). It constructs a fresh Inspect Task for each arm, verifies an identical task/scorer fingerprint, executes Inspect, reads the original per-sample scores, and returns task/scorer revisions, model specification, sampling-configuration hash, and instruction-content hash for campaign-state persistence. The campaign rejects R0/R1 model, sampling, task, or scorer provenance drift; only the instruction-content hash is expected to differ.

For R1, it validates the frozen ExperienceSpec and injects the root CLAUDE.md or AGENTS.md together with each skills/<name>/SKILL.md and Markdown assets under instructions/, knowledge/, and policies/ as external system context. The R1 run never receives the R0 workspace.

CI runs examples/inspect_full_campaign_smoke.py to verify the complete Inspect MockLLM R0 → evidence → collection receipt → frozen experience → fresh R1 path. This is an execution-contract test, not real-provider efficacy evidence.
