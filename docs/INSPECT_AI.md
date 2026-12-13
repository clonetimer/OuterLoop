# Inspect AI integration

Install the optional dependency with: pip install -e ".[inspect]"

Inspect owns task execution and scoring. OuterLoop reads completed logs using inspect_ai.log.read_eval_log; it does not parse the binary .eval format directly and does not invoke a second judge.

The current adapter is deliberately strict:
- the log status must be success;
- every sample must have exactly one numeric score;
- original sample IDs, raw score values, scorer answers, and scorer names are retained;
- Inspect's standard categorical values are mapped with its public value_to_float converter (C=1, I=0, P=0.5, N=0);
- custom score values require an explicit score_to_float mapping, and all mapped values must be finite and within [0, 1].

Run a task with the standard Inspect CLI, e.g. inspect eval path/to/task.py --model provider/model, then pass the resulting log path to read_inspect_samples.

A real model-backed R0/R1 campaign is not claimed until credentials, task, scorer, model configuration, and paired raw logs are supplied and executed.


## External content injection

Use with_external_instructions() to prepend a frozen instruction asset to an existing solver chain:

```python
from inspect_ai import Task
from inspect_ai.solver import generate
from outerloop.inspect_ai import with_external_instructions

task = Task(
    dataset=my_dataset,
    solver=with_external_instructions(generate(), frozen_instructions),
    scorer=my_scorer,
)
```

For a paired campaign, construct R0 and R1 from the same task factory, dataset, scorer, model, and generation configuration. R0 uses the baseline instruction asset; R1 uses the candidate asset. Keep each run's output log separate and record the exact content hash in task metadata. The harness task and scorer are not edited by the evolution process.
