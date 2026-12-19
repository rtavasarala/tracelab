# Running agent evaluations with Harbor

TraceLab defines a small decision task, a keyword agent and a verifier. [Harbor](https://github.com/harbor-framework/harbor) runs the agents and records each trial. The same rules run in process with `tracelab score`, giving you a quick cross-check against the container results.

## Reproduce the benchmark

Use Python 3.13 and uv from the [TraceLab checkout](../README.md). Install the locked Harbor extra. The first two checks below need no container service.

```sh
uv sync --locked --extra harbor
.venv/bin/tracelab score
.venv/bin/tracelab build runs/preview
```

Choose a fresh preview directory for each build. Look at `runs/preview/tl-024/` to see how a row in [cases.tsv](../src/tracelab/cases.tsv) becomes a [Harbor task](https://docs.harborframework.com/tasks/overview).

| Generated file | Purpose |
| --- | --- |
| `instruction.md` | A scenario, question and allowed labels. The solver writes one JSON object to `/tmp/decision.json`. |
| `task.toml` | The dataset split, family, pinned image, network policy, resource limits and timeouts. |
| `solution/solve.sh` | The reference answer used by the oracle control. |
| `tests/test.sh` and `tests/verify.py` | A [Harbor verifier](https://docs.harborframework.com/tasks/verifier) checks the guest network and the submitted file, then writes a binary reward. |
| `tests/answer.txt` | The expected label, reserved for grading. |

### Run the controls

On a Mac with Apple Container installed, check `container system status`. Run `container system start` if needed. The first image pull can require network access on the host. The [Apple provider](../src/tracelab/apple.py) requests an isolated guest, and the verifier requires loopback only.

```sh
.venv/bin/tracelab bench --env apple-container --concurrency 3
.venv/bin/tracelab bench --env apple-container --full --concurrency 3
```

The first command runs one scenario per family against three agents, for nine trials. The full command runs every case against every agent, for 108 trials. The runner generates its own fresh tasks and prints a new run directory. The preview is optional. Stop the service when finished only if you started it and no other work depends on it.

Docker is selectable with `--env docker`. The published baseline used Apple Container. Verify Docker independently before comparing results across runtimes.

## Inspect a missed decision

Set `RUN` to the full directory printed by the runner. The example below reads one synthetic decision and its score. It needs no running guest.

```sh
RUN=runs/bench-REPLACE_WITH_YOUR_RUN
.venv/bin/tracelab check "$RUN"
.venv/bin/python - "$RUN" <<'PY'
from pathlib import Path
import sys
import duckdb

results = duckdb.read_parquet(str(Path(sys.argv[1]) / "results.parquet"))
print(results.filter("agent = 'rules' AND case_id = 'tl-024'")
      .project("case_id, choice, gold, reward").fetchall())
PY
```

Expected result for the [original policy](../src/tracelab/policy.py) is `[('tl-024', 'prepare', 'review_action', 0)]`. The policy missed the request to mail the postcard. The empty agent also scores zero, but for a different reason. It never writes the required file.

The [run checker](../src/tracelab/trials.py) compares the task digests with the checked-out version and reconciles the stored files. A missing or errored trial invalidates the run. Check old runs from their original source revision. The [baseline record](benchmarks.md) includes the task digest.

## Inspect trajectories

The [rules agent](../src/tracelab/agent.py) writes an [Agent Trajectory Interchange Format (ATIF)](https://docs.harborframework.com/agents/atif) record under `jobs/rules/<trial>/agent/trajectory.json`. The pinned integration emits ATIF v1.8. Each trace includes the synthetic request, the chosen label and time spent inside the decision function. That duration excludes guest startup and network latency.

For a separate check of local trace structure, use the demo in the [quickstart](../README.md#try-it-locally), then run the following command.

```sh
.venv/bin/tracelab validate runs/index.sqlite
```

The two demo sessions produce six steps and one observation from seven source events. The [projection](../src/tracelab/atif.py) withholds text and original identifiers. It validates the shape of a conversation in memory. It never turns local conversations into Harbor tasks.

## Compare another policy

1. Record the source revision, policy version and task digest. Keep the [questions](../src/tracelab/bench.py), labels and grader fixed.
2. Change the decision function and run `tracelab score`. Inspect newly correct cases and regressions, especially cases that miss an action requiring review.
3. Run the smoke and full suites in fresh directories. Confirm both controls still behave as expected. Compare the decisions case by case.
4. Use a separate unseen set before claiming improvement on real traffic. This local runner assumes trusted scripts. Keep answer keys, tests, solution files and job artifacts outside the context of any model under evaluation.
