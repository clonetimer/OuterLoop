# Check instructions for contradictory lessons

Use this offline check to flag conflicting instructions before spending an R1 evaluation. An operator supplies a dictionary of equivalent phrases for each side of a decision, the known applicability labels and the specific pairs of contexts that cannot coincide. The checker never requests a model, edits a candidate, approves a version or reads scores, gold, evaluation logs or the campaign state.

## Try the synthetic example

From the repository root, create the [six-generation exercise](OFFLINE_HISTORY.md) in a fresh directory. Then run the following in Bash.

```bash
outerloop lesson-review \
  --campaigns demo-history/series/generation-00{1..6} \
  --policy outerloop/lesson_policy.json \
  --output reviews/telemetry-lessons.json
```

For one candidate, supply just its campaign directory. For a series, supply up to 100 consecutive directories in parent-to-child order. Each generation is checked separately. A later version can deliberately replace earlier guidance. Only instructions that coexist in the same frozen candidate are compared for contradiction.

The example covers six rules. All six candidates have no listed conflict, including v6. Its [critical regression](SERIES_TRENDS.md) still blocks activation. The lesson check makes no judgment about model quality.

## Define an application policy

Start with the [bundled telemetry policy](../outerloop/lesson_policy.json). The following smaller example maps two languages to the same action.

```json
{
  "schema_version": 1,
  "policy_id": "timestamp-v1",
  "scopes": {
    "general": ["general", "通用"],
    "nominal": ["nominal mode", "正常模式"],
    "safe": ["safe mode", "安全模式"]
  },
  "exclusive_scopes": [["nominal", "safe"]],
  "rules": [
    {
      "id": "time-check",
      "require": ["check timestamps", "核对遥测时间戳"],
      "forbid": ["do not check timestamps", "跳过时间戳核查"]
    }
  ]
}
```

For each scope, explicitly list every accepted value of the proposal's `applicability` field. Matching uses the whole normalized field. An ID alone does not become an alias. Confirm that declared scopes describe the text's actual use. The renderer supplies Markdown to the model, so include operational limits in the text too. The checker cannot establish whether conditions written inside prose agree with the metadata.

A required and a forbidden action for the same rule in the same scope conflict, even within a single line. If the scopes differ, the checker requests review unless the policy explicitly lists the pair as mutually exclusive. Exclusivity is symmetric and never inferred transitively. Review and pin the policy independently from the candidate. Use separate scopes for truly distinct operating conditions.

The matcher applies Unicode NFKC, case folding and whitespace normalization to each line. Aliases are literal phrases. ASCII letters, digits and underscores have word boundaries. Chinese phrases can occur within a sentence. Longer aliases cover their nested shorter forms in the same rule, so “do not check timestamps” expresses one negative action. Partially overlapping phrases and certain undeclared negations require review. Unlisted synonyms, negations, quotations, conditional language, cross-line phrases and multiple requirements in one paragraph can produce missed or spurious findings. Manually review all material changes before approval.

Policies accept 1–32 scopes, 1–64 rules and at most 256 aliases in each vocabulary of scopes and actions. Each alias must occupy one line of at most 200 characters. The policy file must fit 256 KiB. Duplicate keys, repeated normalized aliases, nested aliases from different rules and repeated scope pairs are rejected. IDs use the same format as proposal versions. The CLI requires a fresh output path and an independent policy outside the supplied campaigns.

## Interpret findings

| Decision | Exit | Meaning |
| --- | ---: | --- |
| `no_listed_conflict` | 0 | At least one action matched, all asset scopes were recognized, each experience asset matched an action and no listed problem was found. |
| `review` | 3 | An unknown scope, unmapped experience, ambiguous phrase, missing rule coverage or a possible overlap needs attention. |
| `conflict` | 3 | At least one matched rule contains opposite actions in the same scope. |

Each report binds the raw policy bytes and frozen trees by SHA-256. Findings contain only relative paths, hashes, rule and scope IDs, action labels and one-based line numbers when available. Repeated occurrences on one line count once. Each rule, side and scope retains the first location in path and line order with a count of matching lines across assets. Keep reports private because paths and identifiers may be sensitive. No asset text or raw applicability values are copied.

Malformed input and changed files also return 3. Treat a missing report as an error. The CLI verifies the host collection receipt and proposal inventory, including frozen content stopped before R1. Verify the provenance of the host receipt separately. A matching digest by itself cannot authenticate a submitter.

## Check an individual frozen candidate before R1

For a campaign, pass the authorized policy bytes through `run_campaign(..., lesson_policy=policy)`. This opt-in check runs after collection and freezing and before the R1 session starts. A finding stops the campaign. The host retains its report in `frozen.lesson_review` in `campaign-state.json`. The six-generation exercise enables the bundled policy. For a separate host-side check, call the same function directly.

```python
from importlib.resources import files
from outerloop.lesson_review import review_frozen_lessons

policy = files("outerloop").joinpath("lesson_policy.json").read_bytes()
report = review_frozen_lessons(
    frozen_dir, expected_tree_sha256=host_tree_sha256, policy=policy
)
if not report["passed"]:
    raise ValueError("candidate requires content review")
```

Use the host's original collection digest. Preserve the report separately from the frozen assets. Resolve conflicts through a newly reviewed proposal and maintain the original evidence for replay. The checker does not resolve competing instructions automatically.
