# Prototype migration ledger

Source inspected: the conversation attachment outer_loop_evolve.zip (root: outer_loop_evolve/).

## Source inventory

- infra/agent_runtime.py: deterministic tree identity, atomic identity writes, and ExperienceSpec.
- evolution/skills_evolve/evidence.py: explicit evidence allow-list, redaction, size bounds, frozen snapshot.
- evolution/skills_evolve/runtime.py: evolution task and job construction, experience freezing.
- evolution/skills_evolve/model_relay.py: frozen model endpoint, path allow-list, tool denial.
- evolution/skills_evolve/isolation.py: contract validation for no-network, no-GPU, CPU/memory bounds, and read-only evidence.
- evolution/skills_evolve/finish_research.py: container-only completion hook and receipt.
- campaigns/demo/: campaign-specific evidence selection, feedback extraction, and R0/R1 orchestration.
- tools/verify_pair.py: complete row-by-row paired report.
- tests/run_all.py: 17 prototype tests; passed when executed against the supplied archive.
- examples/demo_run/: deterministic stub run artifacts; not real model evidence.

## Normalized API mapping

| Prototype source | Current package | Migration status |
|---|---|---|
| agent_runtime.py tree_digest | outerloop/identity.py | Adapted |
| EvidenceSnapshot | outerloop/evidence.py | Adapted; stricter cross-platform path checks |
| ExperienceSpec | outerloop/experience.py | Adapted; includes structural validation and read-only freeze |
| runtime.py task/job/freeze functions | outerloop/campaign.py, inspect_runtime.py, evolution_runtime.py | Adapter-neutral campaign state machine, Inspect-native R0/R1 runners, and Docker/relay researcher callback implemented; Harbor-specific task/job builder is not copied verbatim |
| model_relay.py | outerloop/model_relay.py, model_relay_server.py, relay_bridge.py | Request guards, host Unix-socket HTTP relay, and in-container loopback bridge implemented; Docker CI verifies upstream credential isolation |
| isolation.py | outerloop/isolation.py and outerloop/docker_sandbox.py | Contract checks plus digest-pinned Docker runtime runner and CI smoke; production relay/isolation audit remains open |
| finish_research.py | outerloop/campaign.py write_collection_receipt | Semantics adapted to a host-owned receipt after a digest-pinned sandbox exits successfully; container cannot self-attest completion |
| demo campaign | outerloop/campaign.py | Adapter-neutral one-shot state machine ported; evidence selection remains callback-owned |
| verify_pair.py | outerloop/paired.py | Simplified normalized API |
| prototype tests/run_all.py | tests/test_core.py | Partial migration; original 17-test suite remains a separate acceptance obligation |

## Required next migration work

1. Port ExperienceSpec and immutable experience freezing with hash-before/after verification.
2. Port model relay with strict endpoint, model, path, header, and tool allow-lists.
3. Replace contract-only isolation checks with an executable container runtime probe.
4. Port completion receipts and process shutdown into a container-only entrypoint.
5. Port campaign state machine and fresh-session R1 orchestration as an adapter-neutral API.
6. Migrate the original 17 prototype tests or document each intentionally replaced assertion.

The repository currently contains a normalized first implementation of the core evidence/content/paired/gate APIs. It does not yet contain the full original prototype source tree. This ledger intentionally makes that boundary explicit.


## Follow-up implementation

The normalized package now also exposes the ExperienceSpec/freeze contract, model relay request guards, and isolation job contract checks. These are pure validation utilities. They do not start a proxy server, launch Docker, or claim process-level isolation.


The original demo's collection receipt and experience package shared a directory, while ExperienceSpec rejects unexpected root files. The normalized campaign separates collected/collection.json from collected/experience/ and verifies the receipt's experience_tree_sha256 before freezing. This avoids freezing the completion receipt into the agent-facing package.


The Docker runtime is a new hardened implementation rather than a verbatim port of the prototype's contract-only checker. It is tested with a digest-pinned BusyBox image in CI. The host-side relay and in-container TCP-to-Unix bridge are now implemented and exercised together by Docker CI. Production provider-specific review, adversarial relay tests, and real external-model campaign remain open.


The Inspect-native runner is a new adapter for the same campaign lifecycle: it constructs fresh Inspect Task objects, checks a stable task/scorer fingerprint, preserves per-item raw scores, and injects the frozen instruction, skill, knowledge, and policy assets into R1. The full Inspect MockLLM campaign is now exercised in CI.
