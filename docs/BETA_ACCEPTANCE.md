# Beta wheel installation check

Run this check on each supported operating system with the exact wheel being evaluated. Use a trusted build and the verifier from its source revision. The verifier uses Python's standard library. You need Python 3.10–3.13 with `venv` and `ensurepip`, a writable temporary directory outside the checkout and permission to run programs there. No model, Docker daemon or optional package extras are needed.

## Run from the checkout

If a wheel is already available, skip the build. Building requires the `build` package and access to the build backend or its local cache.

```bash
python -m build --wheel
python -I scripts/verify_beta_wheel.py --wheel dist --output beta-acceptance.json
```

The same arguments work in PowerShell. If `dist` contains multiple OuterLoop wheels, pass the exact file to `--wheel`. Quote paths containing spaces. Use a new filename for each record. Omit `--output` for a single JSON record on standard output.

## Checks

| Step | Passing behavior |
| --- | --- |
| Installation | A new virtual environment in a temporary path containing spaces installs only the submitted wheel using `pip install --no-index --no-deps`. The package resolves inside that environment. |
| Resources and entry point | The installed CLI, demo and workbench modules with the sample conflict policy and both HTML resources match the archive bytes. The workbench includes a complete script block with the local API and session header. The generated console command lists the expected commands. |
| Synthetic series | Six generations of 30 matched items complete. The higher-scoring v6 is rejected for a critical regression. The synthetic registry still points to v5 and contains five activation records. |
| Reports and workbench | `series-trends --series-state` verifies the complete history. Its JSON matches the data embedded in the standalone HTML and the read-only workbench import. |
| Lesson review | Rechecking the six frozen trees with the installed policy reproduces every pre-R1 finding. All six sample rules match in v6 with no listed conflict. |
| Experience preparation | Replaying the first three generations reproduces the v4 input plan. The repeated lesson is absent from the new input and still present in the frozen source. |
| Overwrite protection | Retrying the demo, composition and report generation against existing outputs returns 3 and leaves the original records unchanged. |

Exit 0 and `"result": "passed"` indicate success on the recorded operating system and Python version. Compare `wheel_sha256` with the independently retained build digest. For acceptance failures, exit 3 and `failed_step` identify where verification stopped. Check the build contents for `package_resources`, local Python support for `venv` or `install`, and the requested destination for `output`. The record omits subprocess output, machine paths, account names and raw approvals.

The verifier removes the temporary environment and synthetic records after the check. It runs the submitted code on the host. A virtual environment provides dependency isolation only. Browser interaction, live network serving, optional integrations, Docker isolation and model quality require separate validation. A passing check grants no release approval.


## Build the local workbench archive

Run this from the repository root after the wheel passes acceptance.

```bash
python -I scripts/package_workbench.py --wheel dist --output OuterLoop-Workbench-R1.1.zip
```

The archive contains a Python zipapp, two launchers and a Chinese startup guide. It requires a local Python 3.10+ interpreter. See [workbench instructions](WORKBENCH.md). The base archive excludes optional dependencies for model access, signing and native tokenizer loading. A successful startup and an offline synthetic exercise qualify only those functions on the recorded operating system.


The two operating systems check out package sources with LF line endings. The builder emits CRLF for the Windows launcher. CI compares the complete archive bytes after exercising each platform. To verify a trusted archive locally, use a new unpacking directory.

```bash
python -m zipfile -e OuterLoop-Workbench-R1.1.zip portable
python -I -S scripts/verify_portable.py portable/OuterLoop.pyz
```

The second check imports from the zipapp, serves the UI on a temporary loopback port and uses an isolated synthetic registry. It checks manual approval and rollback through the HTTP API and confirms that the exported original report stays unchanged. It also exercises an offline profile, a background run, 30 matched items, conflict rejection and saved draft replay. Use this check only with a trusted build.

The separate Inspect job installs both optional SDKs and runs `python scripts/verify_provider_adapters.py`. The script checks parameter binding and initializes LM Studio, OpenAI and Anthropic adapters with placeholder credentials while blocking DNS resolution and connections. It never executes a model evaluation.
