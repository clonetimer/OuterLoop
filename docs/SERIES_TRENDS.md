# Compare a sequence of generations

Use `series-trends` to see whether an improvement over the current baseline coexists with losses on earlier tasks. The analyzer runs locally on completed campaigns. It keeps the original evidence intact and never activates content.

## Generate reports

Supply 2–100 consecutive campaign directories in parent-to-child order. You can begin at any version. Choose fresh output paths outside all input directories.

```bash
outerloop series-trends \
  --campaigns series/generation-001 series/generation-002 series/generation-003 \
  --output reviews/trends.json --html reviews/trends.html
```

Omit `--html` to produce JSON alone. The equivalent Python entry point is `outerloop.series_trends.analyze_series_trends(campaigns)`. Exit 0 means the analysis completed, including when regressions are present. Exit 3 indicates invalid evidence or an output error. Use the existing [experience review](EXPERIENCE_REVIEW.md) for byte budgets, path changes and candidate review findings.

The analyzer reuses the experience review checks for sealed candidate trees, matching host receipts, proposal versions, contiguous parents, unique sessions and a common task, scorer, model and run configuration. It recomputes every paired summary and requires the exact same item IDs throughout. Each campaign must record its R0 instruction digest, rendered R1 digest and an evidence receipt declaring gold exclusion with the same evidence digest as the host record. The analysis checks these recorded values. Verify the provenance of the original artifacts separately.

## Show the recorded outcome

For a full series run with historical protection enabled, include `--series-state series/series-state.json` and all campaigns in order, starting at generation 1. Each decision is checked against its campaign, paired rows, evidence tree and frozen content. The historical rule is recomputed with the same threshold across all generations. Inconsistent activation records and final states fail export. The HTML shows the version active after the selected generation.

This optional input supports completed series and stops for rejection or missing approval. It cannot authenticate an approval, independently reproduce the supplied release gate or establish which version is active today. Approval text, registry paths and timestamps are omitted. Verify signed release evidence separately. Without the series record, the report displays scores without inferring decisions.

## Read the changes

Each generation reports the mean of the paired differences. A negative value means a decline. Every task has equal weight.

| Field | Comparison |
| --- | --- |
| `mean_delta` | Current R1 against its own R0 baseline. Inspect `baseline_changed` when R0 instructions changed from the previous generation. |
| `delta_vs_parent` | Current R1 against the preceding supplied R1. A null value marks the first supplied generation. |
| `delta_vs_first` | Current R1 against the first supplied R1. Earlier versions outside the supplied sequence are excluded. |
| `delta_vs_best` | Current R1 against each item's best R1 through this generation. Zero means every item matches its peak. Ties retain the earliest version to reach that score. |

The per-item peak can come from different versions for different tasks. It describes an accumulated shortfall and may exceed the performance of any single candidate. Inspect `items[].best_version` and `items[].best_score` to locate each reference. Appending generations never changes an earlier observation.

| Synthetic task | R1 at v1 | R1 at v2 | R1 at v3 | v3 minus parent | v3 minus peak |
| --- | ---: | ---: | ---: | ---: | ---: |
| Critical task A | 1.00 | 0.50 | 0.75 | +0.25 | −0.25 |
| Task B | 0.00 | 0.50 | 0.25 | −0.25 | −0.25 |
| Mean | 0.50 | 0.50 | 0.50 | 0.00 | −0.25 |

Task A partially recovered after v2. The unchanged mean conceals two losses relative to the per-item peaks. Use `regressed_vs_best` and `critical_regressions_vs_best` to find such cases.

Within-generation counts use the campaign's original `critical_in_generation` flag. Across generations, a task marked critical at any time stays critical from that point forward. A decline is any strictly negative paired difference. Inspect the individual scores and task variability before deciding whether a change matters.

`context_bytes` measures the UTF-8 length of the actual rendered external prompt, including headings. `context_delta_bytes` measures growth from the previous supplied version. Model tokens and task text are outside this byte count.

## Interpretation and retention

Generations share history and tasks. Treat the series as descriptive, with `independent_replicates` set to false. Do not feed sequential generations into an independent replication analysis or infer a causal model gain from the graph. This command makes no statistical significance or promotion decision.

Both formats can contain item IDs, session IDs, model identifiers and scores. Keep them private, separate from candidate generation. Preserve the original campaigns and verify signed evidence independently before trusting an archived series.

## Optional historical protection during evolution

Set `max_historical_regression_fraction` when calling `run_evolution_series` to apply the same per-item peak comparison before requesting approval. The default `None` preserves the existing release checks. A numeric limit between 0 and 1 adds a separate check alongside the existing gate.

```python
state = run_evolution_series(
    root="series-001",
    registry=registry,
    campaign_runner=campaign_runner,
    gate_evaluator=gate_evaluator,
    approval_provider=approval_provider,
    max_generations=5,
    max_historical_regression_fraction=0.10,
)
```

The first generation establishes the series reference. It must already have a complete on-disk campaign, matching live R0/R1 scores, frozen evidence and content, and verifiable provenance. A previously active registry version outside this series supplies no historical scores.

For every subsequent generation, divide the number of distinct items below their earlier R1 peak by the total matched item count. A fraction strictly above the configured limit rejects the candidate. A decline on any task marked critical so far always rejects it, even at a limit of 1. A limit of 0 disallows all declines. No model calls or retries are made by this check.

Inspect `generations[].historical_gate` in `series-state.json` for the limit, state and tree digests, reasons and per-item declines. A rejected candidate remains registered and inactive. The series stops before calling the approval provider. Changed historical state bytes, inconsistent live scores or unverified inputs instead fail the series. Keep all prior campaign roots intact throughout the run. The check revalidates the accumulated history on each generation, so a long series needs additional local file reads.
