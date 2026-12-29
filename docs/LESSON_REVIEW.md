# Check instructions for contradictory lessons

Use this offline check to flag conflicting instructions before spending an R1 evaluation. An operator supplies a dictionary of equivalent phrases for each side of a decision, the known applicability labels and the specific pairs of contexts that cannot coincide. The checker never requests a model, edits a candidate, approves a version or reads scores, gold, evaluation logs or the campaign state.

## Try the synthetic example

From the repository root, create the [six-generation exercise](OFFLINE_HISTORY.md) in a fresh directory. Then run the following in Bash.

```bash
outerloop lesson-review \
  --campaigns demo-history/series/generation-00{1..6} \
  --policy outerloop/lesson_policy_v2.json \
  --output reviews/telemetry-lessons.json
```

For one candidate, supply just its campaign directory. For a series, supply up to 100 consecutive directories in parent-to-child order. Each generation is checked separately. A later version can deliberately replace earlier guidance. Only instructions that coexist in the same frozen candidate are compared for contradiction.

The example exercises six of the eight bundled rules. All six candidates have no listed conflict, including v6. Its [critical regression](SERIES_TRENDS.md) still blocks activation. The lesson check makes no judgment about model quality.

## Review the scope and wording

The [v2 telemetry policy](../outerloop/lesson_policy_v2.json) contains eight rules, 119 explicit phrases in Chinese and English and eight scopes. The six rules exercised by the demo cover timestamp checks, event windows, counterevidence, evidence gaps, alternative explanations and timeline ordering. Two additional rules check whether to retain missing-frame flags and whether to verify mode transitions.

The policy accepts the general, telemetry, nominal and safe-mode scopes plus attitude control, electrical power, thermal control and TT&C. Only nominal and safe modes are explicitly mutually exclusive. A directive for one subsystem can affect another. For example, power loss can interrupt telemetry.

| Instructions in the same candidate | Scope | Result | Basis |
| --- | --- | --- | --- |
| 检查时间戳。省去时标校验。 | 通用 | conflict | Both actions map to the timestamp rule. |
| 保留丢帧标记 / Remove missing frame flags | 测控 and TT&C | conflict | The two scope labels have the same meaning. |
| 复核时间戳 / Skip the timestamp check | 姿控分系统 and 热控 | review | The scopes can overlap. |
| 复核时间戳 / Skip the timestamp check | 正常模式 and safe mode | no_listed_conflict | The declared modes exclude one another. |
| 不再需要检查时间戳。 | 通用 | review | A negative qualifier occurs outside the matched phrase. |
| 检查时间戳。只保留支持本次诊断的测点。 | 遥测诊断 | review | The second statement has no matching action. |

To replay the regression scenarios from a development checkout, run `pytest tests/test_lesson_policy_v2.py`. The fixtures exercise frozen content, pre-R1 stops and draft replay. They include hand-authored restatements, unlisted wording with no matching alias, examples of unclear polarity and scope combinations. These cases test the listed rules. They do not measure generalization or provide independent model-quality evidence.

### Policy versions and replay

New workbench experiments and the offline example use schema 2. Existing R1.1 experiments keep the [v1 policy](../outerloop/lesson_policy.json) and its original matching behavior. The workbench selects the policy by the recorded whole-file digest for both previews and saved drafts. A digest outside the packaged set stops preview and draft replay. When comparing policies, run the CLI twice with distinct output files. A new review does not replace an earlier campaign receipt, update a draft or grant an additional evaluation.

## Define an application policy

Start with the [v2 telemetry policy](../outerloop/lesson_policy_v2.json). The following smaller example maps two languages to the same action.

```json
{
  "schema_version": 2,
  "policy_id": "timestamp-v2",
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

The matcher applies Unicode NFKC, case folding and whitespace normalization to each line. Aliases are literal phrases. ASCII letters, digits and underscores have word boundaries. Chinese phrases can occur within a sentence. Longer aliases cover their nested shorter forms in the same rule, so “do not check timestamps” expresses one negative action. Partially overlapping phrases and certain undeclared negations require review.

Schema 1 requires one match per experience file. Schema 2 checks each sentence in that file separately. Each line is split on full stops, semicolons, question marks and exclamation marks after normalization. Runs of punctuation with no letters or numbers are ignored. An alias must fit within a single statement. A missing match in one statement triggers `unmapped_statement`, even if a neighboring statement matched. Other asset types contribute recognized actions and ambiguities without requiring a policy match for unrelated prose.

Schema 2 checks the remaining text outside matching phrases for selected negations, exceptions, quotation marks and questions. A hit triggers `ambiguous_action` for that statement. It does not automatically invert the action. Other statements on the line still contribute to the conflict check. Put each instruction in a separate sentence. Comma-linked clauses are checked together, so one known phrase can still mask a separate unfamiliar action within that sentence. Abbreviations and decimals can create extra sentence boundaries. Other unlisted negations, quotation styles, conditions and cross-line phrases can also cause missed or spurious findings. Manually review all material changes before approval.

Policies accept 1–32 scopes, 1–64 rules and at most 256 aliases in each vocabulary of scopes and actions. Each alias must occupy one line of at most 200 characters. The policy file must fit 256 KiB. Duplicate keys, repeated normalized aliases, nested aliases from different rules and repeated scope pairs are rejected. IDs use the same format as proposal versions. The CLI requires a fresh output path and an independent policy outside the supplied campaigns.

## Interpret findings

| Decision | Exit | Meaning |
| --- | ---: | --- |
| `no_listed_conflict` | 0 | At least one action matched, all asset scopes were recognized, each required experience file or statement matched an action and no listed problem was found. |
| `review` | 3 | An unknown scope, unmapped experience, ambiguous phrase, missing rule coverage or a possible overlap needs attention. |
| `conflict` | 3 | At least one matched rule contains opposite actions in the same scope. |

Each report binds the raw policy bytes and frozen trees by SHA-256. Findings contain only relative paths, hashes, rule and scope IDs, action labels and one-based line numbers when available. Schema 2 includes the one-based statement position within the line where available. Ambiguous and unmapped statements each retain the first affected location per file. Repeated occurrences on one line count once. Each rule, side and scope retains the first location in path and line order with a count of matching lines across assets. Keep reports private because paths and identifiers may be sensitive. No asset text or raw applicability values are copied.

Malformed input and changed files also return 3. Treat a missing report as an error. The CLI verifies the host collection receipt and proposal inventory, including frozen content stopped before R1. Verify the provenance of the host receipt separately. A matching digest by itself cannot authenticate a submitter.

## Check an individual frozen candidate before R1

For a campaign, pass the authorized policy bytes through `run_campaign(..., lesson_policy=policy)`. This opt-in check runs after collection and freezing and before the R1 session starts. A finding stops the campaign. The host retains its report in `frozen.lesson_review` in `campaign-state.json`. The six-generation exercise enables the bundled policy. For a separate host-side check, call the same function directly.

```python
from importlib.resources import files
from outerloop.lesson_review import review_frozen_lessons

policy = files("outerloop").joinpath("lesson_policy_v2.json").read_bytes()
report = review_frozen_lessons(
    frozen_dir, expected_tree_sha256=host_tree_sha256, policy=policy
)
if not report["passed"]:
    raise ValueError("candidate requires content review")
```

Use the host's original collection digest. Preserve the report separately from the frozen assets. Resolve conflicts through a newly reviewed proposal and maintain the original evidence for replay. The checker does not resolve competing instructions automatically.
