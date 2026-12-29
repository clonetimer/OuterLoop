# Comparing judge models on fixed anchors

Use `judge-study` when each judge model rated the same reference items. It analyzes previously collected ratings offline. It makes no provider calls and produces no approval or release decision.

## Try the synthetic study

From the repository root, use a fresh report path.

```bash
outerloop judge-study --input examples/judge_study.json --output study.json \
  --bootstrap-resamples 500 --confidence 0.95 --seed 17
```

[The fixture](../examples/judge_study.json) includes six synthetic anchors and three simulated judge models. The first judge gives scores 0.10 above the reference in one group and 0.10 below it in another. Its overall signed bias rounds to zero even though all six ratings differ from the reference.

| Scope | Anchors | Mean bias of mock-a/v1 | MAE of mock-a/v1 |
| --- | ---: | ---: | ---: |
| grounding | 3 | +0.10 | 0.10 |
| reasoning | 3 | −0.10 | 0.10 |
| Overall | 6 | 0.00 | 0.10 |

The CLI records the SHA-256 of the exact input bytes. Invalid inputs and attempts to overwrite a file return exit status 3. To repeat a run with identical arguments, specify a new output path.

## Prepare a matched study

1. Freeze the anchor content, group assignment, rubric, judging prompt and sampling policy before scoring. Save this common protocol and compute its SHA-256 over its exact bytes. Keep the model revision in the run ID. Keep the reference scores private to the evaluator.
2. Obtain one score per anchor from each judge, using at least three distinct judge model IDs. Preserve each original rating log and its protocol digest. Keep failed runs visible in the audit trail. The analysis requires complete coverage.
3. Only after scoring, assemble the evaluator-side JSON using the example schema. Keep the input and report out of candidate generation. Both can disclose reference information.

| Field | Contract |
| --- | --- |
| `schema_version` | Integer 1 |
| `data_kind` | `synthetic` for fixtures or `recorded` for previously collected ratings |
| `gold_scores` | Anchor ID to numeric reference score in [0, 1] |
| `anchor_groups` | Every reference ID assigned to exactly one predeclared group, at least three anchors per group |
| `runs` | Model/revision ID to a record containing `protocol_sha256` and `anchor_scores` |
| `protocol_sha256` | Same 64 lowercase hex digits for every run |
| `anchor_scores` | Exactly the reference IDs, each with a numeric score in [0, 1] |

The CLI rejects duplicate JSON keys, unknown fields, mismatched declared protocols, missing or extra ratings, and insufficient group sizes. Model IDs and protocol digests are supplied by the operator. Independently verify them against retained logs. A `recorded` label alone never authenticates a run.

## Read the result

Inspect `overall` and each entry in `by_group`. Every anchor has equal weight in the overall estimates, so larger groups contribute more.

- `agreement` reports ICC(2,1) and ICC(2,k), their variance components, and pairwise differences between judges. Undefined estimates are null.
- `vs_gold` reports signed error per anchor (judge score minus reference), mean bias, MAE, and RMSE for each model. Even perfectly agreeing judges can share a systematic error.
- Each `agreement.pairwise` entry includes `gold_mae_delta_a_minus_b`. A positive contrast means A had greater mean absolute error than B. The separate `mae` field measures disagreement between the two judges.
- Bootstrap intervals are optional. Use zero resamples to disable them or at least 200 with a fixed seed. The ICC(2,1) interval counts valid resamples. The paired MAE interval resamples common anchor differences. Overall resampling draws from the pooled anchors. Group estimates resample within that group.

These marginal intervals have no multiple-comparison adjustment. Very small groups and dependent anchors limit interpretation. The study describes the supplied judge ratings. Assessing gains in the model under evaluation still requires separate R0/R1 campaigns.
