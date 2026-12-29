# Reviewing accumulated experience

Use `experience-review` to inspect a completed candidate before a human promotion decision. The command reads existing evidence offline. It cannot modify an experience, rerun a task, activate a version or override the release gate.

## Review a candidate

Choose a byte budget for the external instructions and supply campaign directories in parent-to-child order. The command reviews the last candidate. Keep the output outside every input campaign and use a new filename for each report.

```bash
outerloop experience-review \
  --campaigns series/generation-001 series/generation-002 series/generation-003 \
  --max-context-bytes 32768 --check-retention \
  --output reviews/generation-003.json
```

For a content-only review omit `--check-retention`. A single completed campaign is sufficient in that mode. The Python entry point is `outerloop.experience_review.review_experience(campaigns, max_context_bytes=32768, check_retention=True)`.

Each directory must contain a completed `campaign-state.json`, a matching host receipt in `collected/collection.json` and the sealed `frozen_experience/` directory. The reviewer validates the package with the existing Inspect renderer and checks the resulting instruction hash when R1 recorded one. With multiple directories, each package must also contain the versioned `metadata/proposal.json` from the evolution runner. The supplied chain must be contiguous, unique and ordered. It can begin at a later generation. Checks cover only the supplied history, up to 100 generations. Version names establish the declared order. Approval and activation records must be verified separately.

## Interpreting a report

| Field | Interpretation |
| --- | --- |
| `generations` | Per-generation state, tree and rendered-context SHA-256 digests, relative asset paths and file hashes. The report leaves out asset text. |
| `context_bytes`, `excess_bytes` | UTF-8 size of each rendered external instruction string and how far the latest one exceeds the budget. Headings, prefix and separators count. The provider's chat template, task and response are outside this budget. Use a model-specific tokenizer separately for token limits. |
| `duplicate_groups` | Byte-identical files at distinct paths in the latest context. Inspect applicability before consolidating any copies. |
| `historical_reuse` | Exact matches with prior files, including earlier versions and paths. A stable instruction carried across generations consumes space once in R1 and does not trigger a warning by itself. |
| `changed_paths`, `removed_paths`, `restored_paths` | Same-path edits and removals relative to the immediate parent, plus earlier paths reintroduced after an absence. These signals warrant review for conflicting or missing guidance. Semantic contradiction detection remains open. |
| `retention` | Optional comparisons of the latest R1 against every earlier R1. A null value means the check was skipped. |
| `review_reasons` | A budget excess, duplicate, path change, removal, restoration or any observed per-item decline triggers review. |

The renderer uses one root instruction file, `skills/*/SKILL.md` and Markdown under `instructions/`, `knowledge/`, `policies/` and `experience/`. Metadata and other attachments do not consume this context budget.

## Historical task retention

With `--check-retention` the reviewer requires at least two generations, unique sessions, recorded R1 instruction hashes, an explicit model identifier and matching task, scorer and run configuration provenance. A generic `task-bound` placeholder cannot establish model identity.

The reviewer reconstructs each campaign's paired summary using the stored `with` (R1) and `without` (R0) scores. It then pairs the latest R1 with each prior R1 by exact item ID. Every comparison requires identical nonempty item sets. Each decline includes its item ID, change and critical marker. A task marked critical on either side remains critical for the comparison. The mean can be unchanged even when a critical item declines. Campaign summaries retain no slice labels, so use the original score exports with `outerloop compare` for slice analysis.

This diagnostic flags observed declines. It cannot infer statistical significance, independent replications, causation or model effectiveness. Protect the campaign states and reports through the signed audit workflow. Consistent hashes alone cannot authenticate who authored the inputs.

## Exit status and follow-up

- Exit 0 means the requested checks ran without findings.
- Exit 3 with a newly written report means a reviewer should inspect the listed issues. Resolve unwanted changes by producing a new candidate and evaluating it separately. Frozen inputs are preserved, with no automatic trimming or deletion.
- Exit 3 with an error on stderr means the review could not be completed. Correct the inputs or destination. Existing reports are never overwritten.
- Invalid command syntax returns the argument parser's exit code 2.

This command is a separate review step. A clear report grants no approval and makes no change to automated release criteria.
