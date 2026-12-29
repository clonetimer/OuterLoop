# Prepare reviewed content for the next generation

Run [experience review](EXPERIENCE_REVIEW.md) first. Use only authorized historical versions. Composition checks the frozen proposals, host collection and parent chain. A completed campaign may still have been rejected. Verify the approval record for every source you choose.

## Compose a new directory

The [six-generation demo](OFFLINE_HISTORY.md) includes two identical copies of a lesson in v3. To prepare a fresh copy of its v4 input, run the following from the repository root after creating `demo-history`.

```bash
outerloop experience-compose \
  --campaigns demo-history/series/generation-001 demo-history/series/generation-002 demo-history/series/generation-003 \
  --max-context-bytes 1536 --output reviews/for-v4
```

The command writes an independent `current_content/` directory and a `plan.json` with source and output hashes, options, retained assets, omissions and the rendered byte count. The example omits `experience/repeated.md` and retains `experience/lesson-2.md`. The resulting input uses 535 bytes. The v4 candidate adds another lesson, so its R1 context uses 661 bytes. The source v3 stays frozen. Exit 3 indicates a rejected operation. Choose a new destination outside all source campaigns.

## Resolve the selection

| Option | Behavior |
| --- | --- |
| Default | Start with the most recent version. Keep all its root instructions, skills, knowledge and policies. Consolidate optional experiences only when the bytes and declared applicability are identical. |
| `--select v2:experience/lesson-2.md` | Choose a required version, including one absent from the latest tree. If a retained path has different text or applicability across generations, select a version explicitly or exclude that path. |
| `--protect PATH` | Keep this experience even if it duplicates another asset. |
| `--exclude PATH` | Omit this experience from the new input. |
| `--prefer PATH` | Give this experience priority before the remaining optional paths, which are ordered lexically. Repeat in priority order. |
| `--fit-budget` | Skip optional files that would exceed the byte or asset limits and record each omission. Without this option an excess fails the entire operation. Mandatory content must always fit. |

All selection options apply only to experience files and can be repeated for different paths. Review semantic conflicts manually. Put operational applicability conditions in the Markdown body as well as in metadata. The renderer passes the text to the model and uses no separate metadata channel. The byte limit includes UTF-8 headings and separators. Check model-specific token limits separately.

## Bind a reviewed plan

Check the plan, output files and source versions with the reviewer. Retain the printed SHA-256 of the exact accepted plan independently. A digest read from an untrusted submission cannot establish approval. Within a new evidence-building callback, use the following before freezing the snapshot.

```python
from pathlib import Path
from outerloop.experience_compose import add_composed_content

add_composed_content(
    snapshot, Path("reviews/for-v4"),
    expected_plan_sha256=reviewed_digest,
    expected_parent_version="v3",
)
```

Only verified asset bodies enter the snapshot. Keep plans, evaluation reports, approvals and gold data outside the candidate's inputs. Configure `run_campaign(..., max_context_bytes=1536)` to check the newly proposed R1 text again before running it and require a matching returned instruction digest. Use [historical protection](SERIES_TRENDS.md) in the series runner to prevent activation when earlier critical tasks regress. Existing safety gates and explicit human approval still apply.

## Registry recovery

Registration constructs a manifest in a staging copy and checks proposal metadata against the rendered asset inventory. Activation appends and syncs its history before replacing the active pointer. A normal append, sync or replacement failure rolls back the uncommitted tail. A second writer cannot enter while `.activation.lock` exists.

A process kill or storage failure can leave an unresolved lock or record. Stop writers, preserve a copy and reconcile `active.json`, the last complete records in `activation-history.jsonl`, the approval and the registered manifest against the original campaign. Only an operator who has resolved the discrepancy should clear a stale lock. Never infer approval from a partial write.
