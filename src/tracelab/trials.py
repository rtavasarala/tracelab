"""Run only generated synthetic tasks. Reject partial or internally inconsistent jobs."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from harbor.models.trajectories import Trajectory
from harbor.publisher.packager import Packager
from harbor.utils.trajectory_validator import validate_trajectory

from .bench import Case, build, cases
from .policy import decide

AGENTS = {"oracle": "oracle", "nop": "nop", "rules": "tracelab.agent:RulesAgent"}


def inspect_job(job: Path, agent: str, items: list[Case]) -> list[dict]:
    report = json.loads((job / "result.json").read_text())
    stats = report["stats"]
    if (
        not report.get("finished_at")
        or stats["n_errored_trials"]
        or stats["n_completed_trials"] != len(items)
        or report["n_total_trials"] != len(items)
    ):
        raise ValueError(f"Incomplete Harbor job. Inspect {job}")
    pending = {item.id: item for item in items}
    rows = []
    for path in sorted(job.glob("*/result.json")):
        trial = json.loads(path.read_text())
        ident = trial["task_name"]
        item = pending.pop(ident, None)
        if item is None or trial["config"]["agent"]["name"] != AGENTS[agent]:
            raise ValueError(f"Unexpected trial {path}")
        if trial["exception_info"] or trial["reward_valid"] is not True:
            raise ValueError(f"Unscored trial {path}")
        score = trial["verifier_result"]["rewards"]["reward"]
        predicted = None
        if agent == "rules":
            trace = Trajectory.model_validate_json(
                (path.parent / "agent/trajectory.json").read_bytes()
            )
            if (
                trace.agent.name != "tracelab-rules"
                or (trace.extra or {}).get("synthetic") is not True
                or [s.source for s in trace.steps] != ["user", "agent"]
                or not validate_trajectory(trace.model_dump(exclude_none=True))
            ):
                raise ValueError(f"Invalid synthetic ATIF trajectory {path}")
            predicted = json.loads(trace.steps[-1].message)["choice"]
            if (
                trace.session_id != trial["trial_name"]
                or trace.steps[0].message.strip() != item.instruction().strip()
                or predicted != decide(item.family, item.state)
            ):
                raise ValueError(f"Unexpected trajectory {path}")
        expected = int(predicted == item.choice) if agent == "rules" else int(agent == "oracle")
        if score != expected:
            raise ValueError(f"Control or verifier disagreement at {path}")
        rows.append(
            dict(
                case_id=ident,
                family=item.family,
                split=item.split,
                agent=agent,
                choice=predicted,
                gold=item.choice,
                reward=int(score),
                checksum=trial["task_checksum"],
                trial=trial["trial_name"],
            )
        )
    if pending:
        raise ValueError(f"Missing results for {sorted(pending)}")
    return rows


def collect(root: Path, items: list[Case]) -> tuple[list[dict], dict]:
    rows = []
    summary = {}
    checksums = {}
    for name in AGENTS:
        trials = inspect_job(root / "jobs" / name, name, items)
        for row in trials:
            if checksums.setdefault(row["case_id"], row["checksum"]) != row["checksum"]:
                raise ValueError(f"Task changed across agents: {row['case_id']}")
        rows.extend(trials)
        summary[name] = {"points": sum(r["reward"] for r in trials), "trials": len(trials)}
    for group in ("family", "split"):
        part = Counter()
        size = Counter()
        for row in rows:
            if row["agent"] != "rules":
                continue
            size[row[group]] += 1
            part[row[group]] += row["reward"]
        summary["rules_by_" + group] = {k: [part[k], size[k]] for k in sorted(size)}
    return rows, summary


def summarize(root: Path, items: list[Case]) -> dict:
    rows, summary = collect(root, items)
    with duckdb.connect(":memory:") as db:
        db.execute("""CREATE TABLE results (
            case_id VARCHAR, family VARCHAR, split VARCHAR, agent VARCHAR, choice VARCHAR,
            gold VARCHAR, reward INTEGER, checksum VARCHAR, trial VARCHAR)""")
        db.executemany(
            "INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?)", [list(r.values()) for r in rows]
        )
        db.table("results").write_parquet(str(root / "results.parquet"))
    (root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def suite(full: bool) -> list[Case]:
    items = cases()
    if full:
        return items
    return [next(x for x in items if x.family == k) for k in sorted({x.family for x in items})]


def check_run(root: Path) -> dict:
    """Replay the checks from disk without rerunning any agent or rewriting results."""
    folders = {f.name for f in (root / "tasks").iterdir() if f.is_dir()}
    items = suite(full=folders == {c.id for c in cases()})
    if folders != {c.id for c in items}:
        raise ValueError("Expected a complete smoke or full task set")
    rows, summary = collect(root, items)
    if json.loads((root / "summary.json").read_text()) != summary:
        raise ValueError("Stored summary disagrees with raw Harbor results")
    try:
        with duckdb.connect(":memory:") as db:
            table = db.read_parquet(str(root / "results.parquet"))
            if table.columns != list(rows[0]) or sorted(table.fetchall()) != sorted(
                tuple(r.values()) for r in rows
            ):
                raise ValueError("Stored Parquet disagrees with raw Harbor results")
    except duckdb.Error as e:
        raise ValueError("Cannot verify results.parquet") from e
    digests = {}
    with TemporaryDirectory() as tmp:
        reference = Path(tmp) / "reference"
        build(reference, items)
        for case in items:
            digest, _ = Packager.compute_content_hash(reference / case.id)
            current, _ = Packager.compute_content_hash(root / "tasks" / case.id)
            if current != digest:
                raise ValueError(f"Task differs from the checked-out version: {case.id}")
            digests[case.id] = "sha256:" + digest
    providers = set()
    for row in rows:
        name, ident = row["agent"], row["case_id"]
        trial = row["trial"]
        if not trial.startswith(ident + "__") or Path(trial).name != trial:
            raise ValueError(f"Unexpected trial name for {ident}")
        path = root / "jobs" / name / trial
        lock = json.loads((path / "lock.json").read_text())
        env = lock["environment"]
        provider = env.get("import_path") or env.get("type")
        if (
            provider not in {"tracelab.apple:OfflineApple", "docker"}
            or lock["task"]["name"] != ident
            or lock["task"]["digest"] != digests[ident]
            or lock["agent"]["name"] != AGENTS[name]
            or float((path / "verifier/reward.txt").read_text()) != row["reward"]
        ):
            raise ValueError(f"Unexpected environment, task, agent or reward at {path}")
        providers.add(provider)
    if len(providers) != 1:
        raise ValueError("Mixed Harbor environments")
    return {
        "suite_sha256": hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest(),
        "environment": providers.pop(),
        "verified_trials": len(rows),
        "scores": summary,
        "rule_errors": {
            r["case_id"]: {"expected": r["gold"], "observed": r["choice"]}
            for r in rows
            if r["agent"] == "rules" and not r["reward"]
        },
    }


def require_runtime(environment: str) -> Path:
    executable = Path(sys.executable).with_name("harbor")
    if not executable.is_file():
        raise RuntimeError("Run uv sync --locked in TraceLab first")
    tool = "container" if environment == "apple-container" else "docker"
    check = ["container", "list", "--quiet"] if tool == "container" else ["docker", "info"]
    if not shutil.which(tool) or subprocess.run(check, capture_output=True).returncode:
        raise RuntimeError(f"Start {tool} first. Harbor needs a running local runtime.")
    return executable


def run_job(root: Path, name: str, agent: str, concurrency: int, environment: str) -> None:
    executable = require_runtime(environment)
    apple = environment == "apple-container"
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG", "USER") if k in os.environ}
    env.update(
        HARBOR_TELEMETRY="0", LITELLM_LOCAL_MODEL_COST_MAP="True", PYTHON_DOTENV_DISABLED="1"
    )
    log = root / f"{name}.log"
    print(f"Running {name}, see {log}", flush=True)
    with log.open("w") as f:
        subprocess.run(
            [
                str(executable),
                "run",
                "-p",
                str(root / "tasks"),
                "--agent",
                agent,
                "--env",
                "tracelab.apple:OfflineApple" if apple else environment,
                "--jobs-dir",
                str(root / "jobs"),
                "--job-name",
                name,
                "--n-concurrent",
                str(concurrency),
            ],
            env=env,
            stdout=f,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            check=True,
        )
    if apple:
        from .apple import finish_cleanup

        finish_cleanup(root / "jobs" / name)


def run_harbor(full: bool, concurrency: int, environment: str) -> Path:
    require_runtime(environment)
    root = Path("runs") / datetime.now(UTC).strftime("bench-%Y%m%dT%H%M%S%fZ")
    items = suite(full)
    build(root / "tasks", items)
    print(f"Local synthetic job in {root} ({len(items)} tasks per agent)", flush=True)
    for name, agent in AGENTS.items():
        run_job(root, name, agent, concurrency, environment)
        inspect_job(root / "jobs" / name, name, items)
    summarize(root, items)
    print(json.dumps(check_run(root), indent=2))
    return root
