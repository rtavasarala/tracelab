# TraceLab

**Analyze agent traces in SQLite and test routing decisions with [Harbor](https://github.com/harbor-framework/harbor).**

TraceLab helps you answer two questions. What did the user ask the agent to do? How often would a lightweight policy choose the right next step?

The local scanner reads SQLite in a read-only transaction and reports intent, suggested handling and missing tool results. The evaluation suite runs on invented scenarios, so you can reproduce every score without access to anyone’s conversations.

[Quickstart](#try-it-locally) · [SQLite schema](#connect-a-database) · [Harbor evaluation guide](docs/harbor.md) · [Benchmark results](docs/benchmarks.md)

## One decision the baseline gets wrong

> Draft a postcard and mail it to the club.

The keyword policy sees “draft” and predicts `prepare`. The second verb asks for delivery, so the correct handling is `review_action`. Try [case tl-024](src/tracelab/cases.tsv#L25) after cloning the repository.

```sh
printf '%s\n' 'Draft a postcard and mail it to the club.' | PYTHONPATH=src python3.13 -m tracelab parse
```

```json
{"intent": "draft", "handling": "prepare"}
```

The policy only suggests a label. No postcard gets sent. The [verifier](src/tracelab/verifier.py) scores the handling decision zero, and the [Harbor run](docs/harbor.md#inspect-a-missed-decision) preserves the prediction and reward for inspection.

## Baseline results

| Agent | Correct decisions | What the result checks |
| --- | ---: | --- |
| Reference solver | 36/36 | Every generated task has an accepted answer. |
| Empty agent | 0/36 | Missing submissions earn no credit. |
| Keyword policy | 26/36 | The rules solved 21/21 development cases and 5/15 challenge cases. |

All **108 Harbor trials** completed. The rules did especially poorly on indirect requests, quotations and negation. The [36 synthetic cases](src/tracelab/cases.tsv) are visible, so treat them as regression tests. Measuring performance on new requests requires a separate holdout.

## Try it locally

Use Python 3.13 and uv. The core scanner needs no containers, model credentials or third-party Python libraries.

```sh
git clone https://github.com/rtavasarala/tracelab.git
cd tracelab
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

## Evaluate with Harbor

For a quick comparison, `tracelab score` runs the policy in process. For a full evaluation, [Harbor](https://docs.harborframework.com/) runs each task in a disposable guest with a separate scoring script. TraceLab checks that the recorded decisions, task digests, rewards and Parquet rows agree.

The verified path uses Python 3.13, Harbor 0.28.0 and a running Apple Container service. The first run may need to pull the pinned Python image.

```sh
uv sync --locked --extra harbor
.venv/bin/tracelab bench --env apple-container --concurrency 3
.venv/bin/tracelab bench --env apple-container --full --concurrency 3
```

Follow the [Harbor evaluation guide](docs/harbor.md) to inspect a task, validate a structural trajectory, reproduce a score or adapt a policy. See the [benchmark plan](docs/benchmarks.md) for the next experiments.

## Development

```sh
uv sync --locked --extra harbor
.venv/bin/pytest -q
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
```

The [reader](src/tracelab/reader.py), [policy](src/tracelab/policy.py), [cases](src/tracelab/cases.tsv) and [verifier](src/tracelab/verifier.py) are separate so you can change a baseline without changing its answer key.
