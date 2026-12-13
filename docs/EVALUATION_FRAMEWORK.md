# Evaluation framework

This layer is deliberately deterministic and provider-independent. It defines the evaluation contract; an LLM judge may produce ratings, but it cannot change the rubric, evidence corpus, or release gate.

## 1. Versioned rubrics

A rubric has a stable ID, semantic version, ordered criterion IDs, normalized positive weights, optional critical floors, and evidence prerequisites. Its canonical JSON representation is SHA-256 addressed. A score report records the rubric ID, version, and digest so later rubric edits cannot silently rewrite historical evaluations.

```python
from outerloop import Rubric, RubricCriterion, score_rubric

rubric = Rubric(
    rubric_id="general-content",
    version="1.0.0",
    criteria=(
        RubricCriterion("correctness", "Factual correctness", 0.5, critical=True, minimum_score=0.7),
        RubricCriterion("evidence", "Evidence quality", 0.3, evidence_required=True),
        RubricCriterion("clarity", "Clarity and structure", 0.2),
    ),
)
rubric.write("rubric.json")
score = score_rubric(
    rubric,
    {"correctness": 0.9, "evidence": 0.8, "clarity": 1.0},
    evidence_passed=True,
)
```

Weights must sum to one. Every criterion must be present exactly once. An evidence-required rubric cannot be scored as passing without a passing claim-level evidence report. Critical criteria with minimum_score below their floor are returned as critical failures and make the CLI rubric gate reject.

## 2. Claim-level evidence verification

Input contains a frozen evidence mapping and claims with citations:

```json
{
  "evidence": {"spec.md": "The platform stores immutable campaign records."},
  "claims": [{
    "claim_id": "claim-001",
    "citations": [{"source": "spec.md", "quote": "immutable campaign records"}]
  }]
}
```

Citations are checked against exact quote substrings and canonical relative source paths. Missing sources, fabricated quotations, malformed citations, and claims without citations fail closed. The report includes SHA-256 hashes of each evidence source.

**Boundary:** exact-quote matching proves that a cited string exists in the frozen source. It does not prove that the source is authoritative, that the quotation semantically entails the claim, or that the claim is true. Those require a separate semantic/authority review and must not be inferred from this deterministic check.

## 3. Multi-judge calibration

Each judge is calibrated against at least three fixed gold anchors. Calibration reports anchor count, mean absolute error, within-tolerance fraction, and bounded reliability weight. Criterion ratings are aggregated using those weights. The score spread is retained; if it exceeds the configured maximum, the result is marked uncalibrated and needs adjudication rather than silently accepting the average.

Gold anchors are held-out calibration data. They must not be included in candidate-generation evidence or exposed to the evolving agent.

## 4. Agent trajectory evaluation

Trajectory input records task ID, ordered tool calls, arguments, results, and completion evidence. The evaluator checks:
- explicit tool allow-list compliance;
- unique call IDs;
- presence of each tool result;
- forbidden credential-like argument keys;
- completion claims accompanied by a non-empty evidence pointer;
- stable SHA-256 digest of the full trajectory.

It never executes tool calls. This is an execution-trace policy audit, not a semantic measure of whether a tool result was correct or whether the agent achieved the user's intent. Task success remains a separate outcome rubric.

## 5. Offline CLI

```bash
outerloop rubric-score --rubric rubric.json --scores scores.json \
  --evidence-report evidence-report.json --output rubric-report.json

outerloop evidence-check --input claims-and-evidence.json --output evidence-report.json

outerloop judge-consensus --input judges.json --output judge-report.json

outerloop trajectory-check --input trajectory.json \
  --allowed-tools search read_file write_file --output trajectory-report.json
```

The CLI returns exit code 3 for failed evidence checks, uncalibrated judge consensus, policy-violating trajectories, or critical rubric failures. No provider API key is required.

## 6. Statistical and governance boundary

Rubric scores, evidence findings, judge calibration, and trajectory compliance are separate dimensions. Do not collapse them into one unqualified score. Their raw reports and hashes should be retained alongside paired R0/R1 results. P3 release governance can then apply absolute quality, critical-task, safety, slice, and human-approval requirements.

Offline fixtures verify schema, hashing, arithmetic, deterministic aggregation, and fail-closed behavior. They do not establish real-model judge reliability or empirical task quality.
