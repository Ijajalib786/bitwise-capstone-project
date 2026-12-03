"""A stand-in for Claude that makes no network calls.

Used by the tests and by anything that must run offline. It hands back prepared answers, in
order, for each tool name, and records what it was asked.
"""

from dataclasses import dataclass
from typing import Any

from app.llm.client import ToolResult
from app.models.llm import CallPurpose, CallRecord


@dataclass
class RecordedCall:
    purpose: str
    system: str
    content: list[dict[str, Any]]
    tool: dict[str, Any]


class FakeLLM:
    """`answers` maps a tool name to a list of answers. An answer that is an Exception is raised."""

    def __init__(self, answers: dict[str, list[dict[str, Any] | Exception]], model: str = "fake"):
        self.model = model
        self._answers = {name: list(items) for name, items in answers.items()}
        self.calls: list[RecordedCall] = []

    def call_tool(
        self,
        *,
        purpose: CallPurpose,
        system: str,
        content: list[dict[str, Any]],
        tool: dict[str, Any],
    ) -> ToolResult:
        self.calls.append(RecordedCall(purpose, system, content, tool))
        queue = self._answers.get(tool["name"], [])
        if not queue:
            raise AssertionError(f"FakeLLM has no prepared answer left for {tool['name']}")
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        record = CallRecord(purpose=purpose, model=self.model, input_tokens=10, output_tokens=5)
        return ToolResult(data=answer, record=record)
