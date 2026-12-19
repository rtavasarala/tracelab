import json

import pytest

pytest.importorskip("harbor")
from harbor.models.task.task import Task  # noqa: E402

from tracelab.bench import QUESTIONS, build, cases  # noqa: E402
from tracelab.policy import decide  # noqa: E402
from tracelab.verifier import correct, evaluate  # noqa: E402


def test_controls_cover_each_question(tmp_path):
    items = cases()
    assert len(items) == 36
    root = tmp_path / "suite"
    build(root, items)
    for case in items:
        task = Task(root / case.id)
        state = json.loads(task.instruction.split("\n\n")[1])
        assert set(state) == {"question", "state", "family", "choices"}
        assert not any(task.paths.environment_dir.iterdir())
        assert state["state"] == case.state
        assert decide(case.family, case.state) in state["choices"]
        for choice in state["choices"]:
            payload = json.dumps({"choice": choice}).encode()
            assert correct(payload, case.choice) == (choice == case.choice)
    for family, (_, choices) in QUESTIONS.items():
        assert {c.choice for c in items if c.family == family} == set(choices.split())
        assert {c.split for c in items if c.family == family} == {"dev", "challenge"}
    with pytest.raises(FileExistsError):
        build(root, items)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b'{"choice":"read","extra":true}',
        b"read",
        b'{"choice":null}',
        b'{"choice":"delete","choice":"read"}',
        b'["read"]',
        b"\xff",
        b"[" * 1025,
    ],
)
def test_malformed_output_never_passes(payload):
    assert not correct(payload, "read")


def test_missing_or_linked_decision_scores_zero(tmp_path):
    path = tmp_path / "decision.json"
    assert evaluate(path, "read") == 0
    (tmp_path / "elsewhere").write_text('{"choice":"read"}')
    path.symlink_to(tmp_path / "elsewhere")
    assert evaluate(path, "read") == 0


def test_guest_stays_offline(monkeypatch):
    import asyncio

    from harbor.environments.apple_container import AppleContainerEnvironment

    from tracelab.apple import IDLE, OfflineApple
    from tracelab.bench import IMAGE

    calls = []

    async def record(self, args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(AppleContainerEnvironment, "_run_container_command", record)
    env = object.__new__(OfflineApple)
    with pytest.raises(RuntimeError, match="pinned"):
        asyncio.run(env._run_container_command(["run", "foreign-image"]))
    for args in (
        ["run", "-d", IMAGE, "sh", "-c", "sleep infinity"],
        ["stop", "abc"],
        ["exec", "abc", "python3"],
    ):
        asyncio.run(env._run_container_command(args))
    assert calls == [
        ["run", "--network", "none", "-d", IMAGE, *IDLE],
        ["stop", "--time", "1", "abc"],
        ["exec", "abc", "python3"],
    ]


def test_harbor_error_and_wrong_control_are_rejected(tmp_path):
    from tracelab.trials import inspect_job

    case = cases()[0]
    job = tmp_path / "result.json"
    trial = tmp_path / "trial/result.json"
    trial.parent.mkdir()
    job.write_text(
        json.dumps(
            {
                "finished_at": "2000-01-01",
                "n_total_trials": 1,
                "stats": {"n_errored_trials": 1, "n_completed_trials": 1},
            }
        )
    )
    with pytest.raises(ValueError, match="Incomplete"):
        inspect_job(tmp_path, "nop", [case])
    job.write_text(job.read_text().replace('"n_errored_trials": 1', '"n_errored_trials": 0'))
    with pytest.raises(ValueError, match="Missing"):
        inspect_job(tmp_path, "nop", [case])
    result = {
        "task_name": case.id,
        "config": {"agent": {"name": "nop"}},
        "exception_info": None,
        "reward_valid": False,
        "verifier_result": {"rewards": {"reward": 1.0}},
    }
    trial.write_text(json.dumps(result))
    with pytest.raises(ValueError, match="Unscored"):
        inspect_job(tmp_path, "nop", [case])
    trial.write_text(json.dumps({**result, "reward_valid": True}))
    with pytest.raises(ValueError, match="disagreement"):
        inspect_job(tmp_path, "nop", [case])


def test_cleanup_is_limited_to_finished_trials_and_pinned_image():
    from tracelab.apple import disposable_ids

    def guest(ident, state, image):
        return dict(configuration=dict(id=ident, image=dict(reference=image)), status=state)

    guests = [
        guest("a", "stopped", "img"),
        guest("b", "running", "img"),
        guest("c", "stopped", "other"),
        guest("d", "stopped", "img"),
    ]
    assert disposable_ids(guests, {"a", "b", "c"}, "img") == ["a"]


def test_recheck_detects_drift_in_inputs_and_saved_scores(tmp_path, monkeypatch):
    from harbor.publisher.packager import Packager

    from tracelab import trials

    items = trials.suite(False)
    build(tmp_path / "tasks", items)
    rows = []
    for item in items:
        digest, _ = Packager.compute_content_hash(tmp_path / "tasks" / item.id)
        for name, agent in trials.AGENTS.items():
            trial = item.id + "__test"
            folder = tmp_path / "jobs" / name / trial
            (folder / "verifier").mkdir(parents=True)
            lock = {
                "agent": {"name": agent},
                "environment": {"import_path": "tracelab.apple:OfflineApple"},
                "task": {"name": item.id, "digest": "sha256:" + digest},
            }
            (folder / "lock.json").write_text(json.dumps(lock))
            score = int(name != "nop")
            (folder / "verifier/reward.txt").write_text(str(score))
            rows.append(
                dict(
                    case_id=item.id,
                    family=item.family,
                    split=item.split,
                    agent=name,
                    choice=item.choice if name == "rules" else None,
                    gold=item.choice,
                    reward=score,
                    checksum="test",
                    trial=trial,
                )
            )
    monkeypatch.setattr(trials, "collect", lambda root, cases: (rows, {"test": 1}))
    trials.summarize(tmp_path, items)
    assert trials.check_run(tmp_path)["verified_trials"] == 9
    (folder / "verifier/reward.txt").write_text("0")
    with pytest.raises(ValueError, match="reward"):
        trials.check_run(tmp_path)
    (folder / "verifier/reward.txt").write_text("1")
    (tmp_path / "tasks" / items[0].id / "instruction.md").write_text("changed")
    with pytest.raises(ValueError, match="Task differs"):
        trials.check_run(tmp_path)
    (tmp_path / "results.parquet").write_bytes(b"broken")
    with pytest.raises(ValueError, match="results.parquet"):
        trials.check_run(tmp_path)
    (tmp_path / "summary.json").write_text("{}")
    with pytest.raises(ValueError, match="summary"):
        trials.check_run(tmp_path)
