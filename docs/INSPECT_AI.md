# Inspect AI integration

Install the optional dependency with: pip install -e ".[inspect]"

Inspect owns task execution and scoring. OuterLoop reads completed logs using inspect_ai.log.read_eval_log; it does not parse the binary .eval format directly and does not invoke a second judge.

The current adapter is deliberately strict:
- the log status must be success;
- every sample must have exactly one numeric score;
- original sample IDs and scorer answers are retained;
- values are not silently normalized. A campaign must define a documented score mapping to [0, 1] before calling the paired comparator.

Run a task with the standard Inspect CLI, e.g. inspect eval path/to/task.py --model provider/model, then pass the resulting log path to read_inspect_samples.

A real model-backed R0/R1 campaign is not claimed until credentials, task, scorer, model configuration, and paired raw logs are supplied and executed.
