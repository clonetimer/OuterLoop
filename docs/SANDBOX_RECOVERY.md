# Diagnosing a stopped evolution campaign

A campaign root belongs to one attempt. Keep the failed root and its original R0
logs. Never copy a partial candidate, a completion receipt or an R1 session into a
new run. Start a separate campaign with a new root only after the operator has
reviewed the failure and approved a new evaluation budget.

## Read the last durable state

Open `campaign-state.json`. The `phase` records the last completed step.
A caught exception sets `status` to `failed`, and an operator interrupt
(`KeyboardInterrupt` or `SystemExit`) sets it to `interrupted`. Abrupt host loss
may leave the last checkpoint unchanged. Treat any incomplete record as unresolved.

For a returned Docker result, the `sandbox` object includes the generated
`container_name`, immutable `image`, `exit_code`, `timed_out`,
`cleanup_verified`, `duration_seconds` and `output_truncated`. The host retains
up to 64 KiB from each stream in memory. It drains the remainder and leaves raw
stream contents out of this record. Docker log persistence is disabled for the job.

| Observation | Required follow-up |
| --- | --- |
| `timed_out=true` | The runner killed the Docker client at the budget limit and reports code 124. Verify cleanup before starting another run. |
| Nonzero exit, no timeout | Investigate the command, image and resource limits. Code 137 alone does not identify the cause of termination. |
| `cleanup_verified=false` | Treat all output as untrusted. Check the correct Docker daemon, locate the recorded container, and confirm removal before touching its output. |
| No returned result | Inspect the last durable checkpoint and host Docker inventory. A missing result cannot establish successful cleanup. |

The runner attempts forced removal of its generated name with a 20-second timeout
even when automatic removal was requested. A second, exact-name all-container
lookup has a 10-second timeout. Only a successful empty lookup verifies removal.
These cleanup budgets are in addition to the run timeout. Failed or unverified
Docker runs cannot move a candidate into collection, issue a host receipt or start
R1. A changed evidence tree also blocks that receipt. Offline callbacks without a
Docker container report null name and null cleanup status.

## Exercise the recovery path

Run `python examples/docker_sandbox_smoke.py` with `OUTERLOOP_TEST_IMAGE` set to
the locally built immutable image ID. CI exercises an explicit exit, a bounded
sleep exceeding its timeout, a bounded PID pressure check and an independent
successful relay task. The pressure check runs in its own four-PID container.
It verifies the cgroup limit, keeps children waiting on a pipe, checks that the
next child is refused at the limit, releases the children and verifies that a
fresh child can run. It makes at most four simultaneous child requests. The
probe requires verified container cleanup. The exit and timeout probes must
also disappear from Docker's inventory.
The unit tests simulate termination, output truncation and daemon errors without
exhausting host resources. Host crash cleanup, disk quotas and memory exhaustion require separate operational validation.
