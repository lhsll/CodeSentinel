"""Test Agent: executes the project's test command inside the sandbox and reports results."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codesentinel.agents.base import AgentContext, AgentResult, AgentSpec, BaseAgent
from codesentinel.agents.schemas import TestInput, TestOutput
from codesentinel.core.enums import AgentStatus

if TYPE_CHECKING:
    from codesentinel.testing.runner import TestRunner


class TestAgent(BaseAgent):
    __test__ = False
    spec = AgentSpec(
        name="test",
        role="Test Agent",
        description="Runs the detected test suite in the sandbox and summarises pass/fail counts.",
        input_schema=TestInput,
        output_schema=TestOutput,
        tools=("run_tests",),
        timeout_s=420.0,
        max_retries=0,
        model_role="test",
        uses_model=False,
    )

    def __init__(self, runner: TestRunner | None = None) -> None:
        super().__init__()
        self._runner = runner

    async def execute(self, agent_input: TestInput, ctx: AgentContext) -> AgentResult:
        import asyncio

        runner = self._runner
        if runner is None:
            from codesentinel.testing.runner import TestRunner

            runner = TestRunner()
        result = await asyncio.to_thread(
            runner.run,
            workdir=agent_input.workdir,
            command=agent_input.command,
            timeout_s=agent_input.timeout_s,
            kind=agent_input.kind,
            task_id=ctx.task_id,
        )
        output = TestOutput(
            status=result.status,
            exit_code=result.exit_code,
            passed=result.passed,
            failed=result.failed,
            errors=result.errors,
            skipped=result.skipped,
            duration_ms=result.duration_ms,
            excerpt=result.output_excerpt,
            command=result.command,
            notes=result.notes,
        )
        return AgentResult(agent=self.spec.name, status=AgentStatus.SUCCEEDED, output=output)
