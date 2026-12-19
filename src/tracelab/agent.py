"""A local Harbor agent for the synthetic TraceLab decisions."""

import json
import shlex
from time import perf_counter_ns

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.trajectories import Agent, Step, Trajectory

from .policy import decide


class RulesAgent(BaseAgent):
    capabilities = AgentCapabilities(atif=True)

    @staticmethod
    def name() -> str:
        return "tracelab-rules"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        pass

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext):
        request = json.loads(instruction.split("\n\n", 1)[1])
        start = perf_counter_ns()
        choice = decide(request["family"], request["state"])
        elapsed = perf_counter_ns() - start
        if choice not in request["choices"]:
            raise ValueError("Out-of-domain choice")
        response = json.dumps({"choice": choice})
        result = await environment.exec(f"printf '%s' {shlex.quote(response)} > /tmp/decision.json")
        if result.return_code:
            raise RuntimeError("Failed to write decision")
        context.metadata = {"choice": choice, "decision_ns": elapsed}
        trace = Trajectory(
            session_id=self.logs_dir.parent.name,
            agent=Agent(name=self.name(), version=self.version()),
            steps=[
                Step(step_id=1, source="user", message=instruction),
                Step(step_id=2, source="agent", message=response, llm_call_count=0),
            ],
            extra={"synthetic": True, "family": request["family"], "decision_ns": elapsed},
        )
        (self.logs_dir / "trajectory.json").write_text(trace.model_dump_json(exclude_none=True))
