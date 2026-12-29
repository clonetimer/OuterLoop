# Enforce a model-specific external context allowance

Use an independently identified tokenizer and the context limit of the intended deployment. The original byte limit remains in force during [experience composition](EXPERIENCE_COMPOSE.md). The optional token policy adds a second check on the entire rendered external instruction string, including headings, prefix and separators.

`remaining_tokens = max_tokens - reserved_tokens - context_tokens`

Zero remaining tokens is acceptable. Both settings must be integers with `0 < reserved_tokens < max_tokens`. Reserve enough for the longest task, chat formatting, tool definitions, generated answer and other model-specific overhead. Verify the complete request against the serving system separately. A local count cannot establish the provider's chat formatting or effective context length.

## Offline CLI

Install the optional `tokens` extra in the environment that runs the host checks. For an offline installation, include the package and dependencies in the local wheel directory.

```bash
python -m pip install --no-index --find-links ./wheels "outerloop[tokens]"
```

Use all six token options together. The model identifier must match the latest campaign's R1 record. Keep the tokenizer and approved SHA-256 outside the submitted campaign. The CLI reads the exact verified file bytes locally and never requests a tokenizer or model from a remote service.

```bash
outerloop experience-compose \
  --campaigns series/generation-001 series/generation-002 \
  --output reviews/next --max-context-bytes 32768 \
  --tokenizer-json trusted/tokenizer.json --tokenizer-sha256 "$TOKENIZER_SHA256" \
  --tokenizer-id "$TOKENIZER_REVISION" --model-spec "$MODEL_SPEC" \
  --max-tokens 8192 --reserved-tokens 4096
```

The numbers above are illustrative. Verify both the file fingerprint and its association with the exact deployed model revision independently. Never accept a fingerprint solely because it came with the submitted file. The loader disables saved truncation and padding, suppresses added special tokens and rejects BPE dropout. Two encodings must yield identical token IDs. A missing package, fingerprint mismatch, encoder failure or incomplete configuration rejects the operation.

The default behavior rejects an excess. `--fit-budget` may skip whole optional experiences in priority order. An omission due to the token limit has reason `token_budget`. The renderer measures each retained combination as a whole. Required assets must always fit. Invalid tokenization never triggers selective removal.

## Verify before importing and running R1

Use the same policy when importing the reviewed plan into an evidence snapshot. A later candidate can change the prompt, so repeat the check immediately before the new R1 run with `run_campaign(..., token_budget=budget)`.

```python
from pathlib import Path

from outerloop.experience_compose import add_composed_content
from outerloop.token_budget import TokenBudget

budget = TokenBudget.from_file(
    Path("trusted/tokenizer.json"),
    expected_sha256=trusted_fingerprint,
    tokenizer_id=tokenizer_revision,
    model_spec=model_spec,
    max_tokens=8192,
    reserved_tokens=4096,
)
add_composed_content(
    snapshot,
    Path("reviews/next"),
    expected_plan_sha256=reviewed_plan_fingerprint,
    expected_parent_version=parent_version,
    token_budget=budget,
)
```

The plan stores `token_budget` with model and tokenizer identifiers, engine version, file fingerprint, rendered text and token sequence digests, counts and decision. The receipt omits the input text, token IDs and local filenames. Import requires exact replay, including the engine version and policy. An existing plan without this check can still be imported without a token policy. To add a policy, prepare and review a fresh plan.

For a trusted local implementation with another file format, supply `TokenBudget(..., encode=encode_full_text)` directly in Python. The callable receives a string and returns a nonempty list or tuple of nonnegative integer IDs. It must run locally, account for the entire input and avoid truncation, padding and special tokens. This path records `engine="injected"` and a null file fingerprint. The caller must verify the encoder implementation and model binding. A custom function can silently omit input, so do not accept executable callbacks supplied by a candidate.

## Small reproducible check without a model

After the [six-generation demo](OFFLINE_HISTORY.md), run the following in an environment with the `tokens` extra. This deliberately small local vocabulary exercises the file loader, planning and receipt. It maps many words to the same unknown token and provides no capacity estimate for a production model.

```python
from hashlib import sha256
from pathlib import Path
from tokenizers import Tokenizer, models, pre_tokenizers
from outerloop.experience_compose import compose_experience
from outerloop.token_budget import TokenBudget

toy = Tokenizer(models.WordLevel({"[UNK]": 0, "状态": 1, "指令": 2}, unk_token="[UNK]"))
toy.pre_tokenizer = pre_tokenizers.Whitespace()
raw = toy.to_str().encode("utf-8")
path = Path("toy-tokenizer.json")
with path.open("xb") as file:
    file.write(raw)

policy = TokenBudget.from_file(
    path, expected_sha256=sha256(raw).hexdigest(),
    tokenizer_id="toy-word-level-v1", model_spec="mockllm/outerloop-demo",
    max_tokens=512, reserved_tokens=128,
)
plan = compose_experience(
    [Path(f"demo-history/series/generation-{i:03d}") for i in range(1, 4)],
    output=Path("toy-token-plan"), max_context_bytes=1536, token_budget=policy,
)
print(plan["context_bytes"], plan["token_budget"]["context_tokens"])
```

With tokenizers 0.23.3 the example measures 535 UTF-8 bytes and 69 toy tokens. The remaining allowance is 315 tokens. No external model or gold answers are needed.
