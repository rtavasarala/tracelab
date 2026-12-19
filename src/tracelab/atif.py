"""Validate structural trajectories locally without serializing any conversation text."""

from itertools import groupby
from pathlib import Path

from harbor.models.trajectories import (
    Agent,
    Observation,
    ObservationResult,
    Step,
    ToolCall,
    Trajectory,
)
from harbor.utils.trajectory_validator import validate_trajectory

from .reader import snapshot


def project(events):
    sources = {
        "system": "system",
        "user": "user",
        "assistant": "agent",
        "tool_request": "agent",
        "tool_result": "system",
    }
    steps = []
    pairs = 0
    for i, (position, role, link, peer) in enumerate(events, 1):
        if position != i or role not in sources:
            raise ValueError("Unexpected structural event")
        calls = observation = None
        if link == "paired":
            if (
                role not in {"tool_result", "tool_request"}
                or not isinstance(peer, int)
                or not 1 <= peer <= len(events)
            ):
                raise ValueError("Invalid tool link")
            reverse = "tool_result" if role == "tool_request" else "tool_request"
            if events[peer - 1] != (peer, reverse, "paired", i) or (peer > i) != (
                role == "tool_request"
            ):
                raise ValueError("Invalid reciprocal tool link")
            if role == "tool_result":
                continue
        elif peer is not None:
            raise ValueError("Unexpected tool link")
        if role == "tool_request":
            key = f"call-{position}"
            calls = [ToolCall(tool_call_id=key, function_name="tool", arguments={})]
            if peer:
                pairs += 1
                observation = Observation(
                    results=[
                        ObservationResult(
                            source_call_id=key, content="[withheld]", extra={"step": peer}
                        )
                    ]
                )
        steps.append(
            Step(
                step_id=len(steps) + 1,
                source=sources[role],
                message="[withheld]",
                tool_calls=calls,
                observation=observation,
                extra={"role": role, "step": position},
            )
        )
    trace = Trajectory(
        agent=Agent(name="generic", version="unknown"),
        steps=steps,
        extra={"structural_only": True, "training_eligible": False},
    )
    if len(steps) + pairs != len(events) or not validate_trajectory(
        trace.model_dump(exclude_none=True)
    ):
        raise ValueError("Invalid structural projection")
    return trace, pairs


def validate(path: Path) -> dict:
    counts = dict(sessions=0, events=0, steps=0, observations=0)
    with snapshot(path) as db:
        rows = db.execute(
            "SELECT session_num,step,role,link,peer FROM events ORDER BY session_num,step"
        )
        for _, group in groupby(rows, lambda r: r[0]):
            events = [row[1:] for row in group]
            trace, pairs = project(events)
            counts["sessions"] += 1
            counts["events"] += len(events)
            counts["steps"] += len(trace.steps)
            counts["observations"] += pairs
    return counts
