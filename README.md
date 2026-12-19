# TraceLab

TraceLab reads conversation events from local SQLite databases and estimates what users are asking for. It reports intent, handling suggestions and tool-call coverage. You can run the scanner and keyword baseline entirely with Python 3.13. An optional Harbor integration runs synthetic tasks in disposable guests.

## Try it locally

From the checkout, create a synthetic database, scan it, and classify a single request.

```sh
uv sync --locked
mkdir -p runs
uv run --locked tracelab demo runs/example.sqlite
uv run --locked tracelab scan runs/example.sqlite --call call_id --tool tool_name --catalog runs/index.sqlite
printf '%s\n' 'Compare the two diagrams' | uv run --locked tracelab parse
uv run --locked tracelab score
```

The example has two sessions and seven events. One tool request has a matching result. Another has no observed result. The single request produces `{"intent": "compare", "handling": "read"}`.

Without uv, run `PYTHONPATH=src python3.13 -m tracelab --help` from the repository root. The core has no runtime dependencies outside the standard library.

## Connect a database

Point `scan` at a local table or view. The reader opens one SQLite transaction with `mode=ro` and `query_only` enabled. It never accepts SQL fragments. Adapt joins or custom roles in a separate local staging database if needed.

| Option | Default | Meaning |
| --- | --- | --- |
| `--table` | `events` | Table or view |
| `--session` | `session_id` | Nonempty session key |
| `--position` | `position` | Integer ordering key, unique within each session |
| `--role` | `role` | `user`, `assistant`, `system`, `tool_request` or `tool_result` |
| `--text` | `content` | Text of user turns. NULL yields an unclear prediction |
| `--call` and `--tool` | Disabled | Map both columns for request/result pairing |
| `--deleted` | Disabled | Include only rows where this column is NULL |
| `--catalog` | Disabled | Write a new owner-only SQLite file. Existing destinations are refused |

For example, map a table with different column names and exclude soft-deleted rows.

```sh
uv run --locked tracelab scan /path/to/events.sqlite \
  --table messages --session thread --position seq --role kind --text body \
  --call invocation_id --tool operation --deleted deleted_at
```

Without `--deleted` the reader considers every row in the selected table or view. Use an authorized, filtered source. A match requires exactly one request followed by one result for the same session, call ID and nonempty tool name. Ambiguous, reversed, missing and mismatched links remain separate. A matched pair says nothing about task success.

## Privacy and limits

- By default, the scanner prints only aggregate counts. The optional catalog holds session ordinals, step ordinals, roles, predicted labels and link metadata. It omits source IDs, absolute timestamps, prompts, responses, tool names, arguments and call IDs. Ordinals can change when the source changes.
- Treat even derived counts and timing patterns as sensitive. Keep input databases, catalogs, logs and runs outside version control. A local catalog is a snapshot. Rebuild it after source changes, and apply your retention policy to previous copies.
- `parse` reads standard input. Avoid putting private requests in command-line arguments or shell history. No model endpoint or account is needed.
- Predictions use English keywords. Quotes, negation, context and indirect requests can fool them. A handling label never grants permission, executes an action or supplies a training reward.

## Evaluate

`tracelab score` evaluates the same rules used by the scanner on 36 original synthetic cases across intent, handling and recovery. See the [benchmark results and next experiments](docs/benchmarks.md).

For the optional Harbor checks, install the extra and run with a local container service. The first run may need to pull the pinned Python image. Each generated task requests an offline guest and the verifier requires loopback only.

```sh
uv sync --locked --extra harbor
.venv/bin/tracelab validate runs/index.sqlite
.venv/bin/tracelab build runs/preview
.venv/bin/tracelab bench --env apple-container --concurrency 3
.venv/bin/tracelab bench --env apple-container --full --concurrency 3
```

`validate` checks content-free ATIF trajectories in memory. A paired result becomes one observation and every other event retains a step. `build` renders the synthetic dataset in a new directory. `bench` generates its own fresh dataset. The short run tests one case per family. The full run tests all 36 cases with a reference solver, an empty agent and the rules agent. The Apple provider is tied to Harbor 0.28.0. Docker is also selectable with `--env docker` and needs separate platform verification.

Run `.venv/bin/tracelab check runs/bench-...` with the printed run directory to reconcile task digests, agent outputs, rewards, summaries and Parquet rows. Use the same source revision. Failed or missing trials invalidate the run. Only trusted synthetic scripts should use this runner. Keep answers, tests, solution files and run directories away from any solver you evaluate.

## Development

```sh
uv sync --locked --extra harbor
.venv/bin/pytest -q
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
```

The [reader](src/tracelab/reader.py), [policy](src/tracelab/policy.py), [cases](src/tracelab/cases.tsv) and [verifier](src/tracelab/verifier.py) are separate so you can change a baseline without changing its answer key.
