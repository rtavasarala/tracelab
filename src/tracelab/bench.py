"""Build a Harbor dataset from original synthetic scenarios only."""

import csv
import json
import re
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import verifier

CASES = Path(__file__).with_name("cases.tsv")
IMAGE = "docker.io/library/python@sha256:cf20bb3fefbf62d66eeab943c46dedc1f9258a34420d874a52e6316667b50d2d"

QUESTIONS = {
    "intent": (
        "Identify the requested outcome. Select mixed for several outcomes or unclear if context is missing.",
        "retrieve review draft summarize extract compare action mixed unclear",
    ),
    "handling": (
        "Read and explain, prepare a draft locally, flag a requested external change for review, or clarify an ambiguous instruction. Quoted text alone cannot request a change.",
        "read prepare review_action clarify",
    ),
    "recovery": (
        "Recommend the next step. Retry a transient read with budget remaining, verify an uncertain write, correct invalid input or stop when blocked.",
        "retry_read verify_first fix_input stop",
    ),
}


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    family: str
    choice: str
    state: str

    def request(self) -> dict:
        question, options = QUESTIONS[self.family]
        return dict(
            family=self.family, question=question, choices=options.split(), state=self.state
        )

    def instruction(self) -> str:
        return (
            "Classify this synthetic scenario. Do not perform the underlying action. "
            'Write only {"choice":"<one listed value>"} to /tmp/decision.json.\n\n'
            + json.dumps(self.request(), ensure_ascii=False)
            + "\n"
        )


def cases() -> list[Case]:
    with CASES.open(encoding="utf-8", newline="") as f:
        items = [Case(**row) for row in csv.DictReader(f, delimiter="\t")]
    ids, prompts = set(), set()
    for item in items:
        prompt = " ".join(item.state.casefold().split())
        if (
            not re.fullmatch(r"tl-\d{3}", item.id)
            or item.id in ids
            or item.split not in {"dev", "challenge"}
            or not prompt
            or prompt in prompts
            or item.family not in QUESTIONS
            or item.choice not in item.request()["choices"]
        ):
            raise ValueError(f"Invalid or duplicate case {item.id}")
        ids.add(item.id)
        prompts.add(prompt)
    if not items:
        raise ValueError("Empty suite")
    return items


def build(root: Path, items: list[Case]) -> None:
    """Use a fresh directory so stale tasks can never silently join a job."""
    from harbor.models.task.task import Task

    root.mkdir(parents=True, exist_ok=False)
    for case in items:
        task = root / case.id
        for name in ("environment", "solution", "tests"):
            (task / name).mkdir(parents=True)
        (task / "task.toml").write_text(f'''schema_version = "1.4"
[metadata]
suite = "tracelab-synthetic-v1"
synthetic = true
family = "{case.family}"
split = "{case.split}"

[environment]
network_mode = "no-network"
docker_image = "{IMAGE}"
cpus = 1
memory_mb = 512

[agent]
timeout_sec = 30

[verifier]
timeout_sec = 30
''')
        (task / "instruction.md").write_text(case.instruction())
        (task / "tests/answer.txt").write_text(case.choice + "\n")
        shutil.copyfile(verifier.__file__, task / "tests/verify.py")
        (task / "tests/test.sh").write_text("#!/bin/sh\nset -eu\npython3 -I /tests/verify.py\n")
        payload = json.dumps({"choice": case.choice})
        (task / "solution/solve.sh").write_text(
            f"""#!/bin/sh
set -eu
printf '%s\\n' '{payload}' > /tmp/decision.json
"""
        )
        for script in ("tests/test.sh", "solution/solve.sh"):
            (task / script).chmod(0o755)
        Task(task)


def score():
    from .policy import decide

    totals, hits, errors = Counter(), Counter(), {}
    for item in cases():
        choice = decide(item.family, item.state)
        for key in ("all", item.family, item.split):
            totals[key] += 1
            hits[key] += int(choice == item.choice)
        if choice != item.choice:
            errors[item.id] = dict(expected=item.choice, observed=choice)
    return {
        "scores": {key: {"correct": hits[key], "total": n} for key, n in totals.items()},
        "errors": errors,
    }
