"""Call Claude and turn its answer into a checked Python object, with one repair attempt."""

from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.llm.errors import LLMBadOutput, LLMError, LLMNoToolCall
from app.models.llm import CallPurpose, CallRecord

T = TypeVar("T")


def _describe(error: Exception) -> str:
    """What was wrong, in a few words. Never quotes the values themselves."""
    if isinstance(error, ValidationError):
        parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:3]]
        return "; ".join(parts)
    return str(error)[:200]


def call_validated(
    client: LLMClient,
    *,
    purpose: CallPurpose,
    system: str,
    content: list[dict[str, Any]],
    tool: dict[str, Any],
    build: Callable[[dict[str, Any]], T],
) -> tuple[T, list[CallRecord]]:
    """`build` turns the tool input into the result, raising ValueError if it is unusable.

    One repair attempt is allowed, for an unusable answer or for a reply that skipped the tool.
    The second call repeats the request and says what was wrong. More than that would only hide
    a prompt or schema problem. Every call made is counted, even in a failure.
    """
    records: list[CallRecord] = []
    try:
        result = client.call_tool(purpose=purpose, system=system, content=content, tool=tool)
        records.append(result.record)
        try:
            return build(result.data), records
        except (ValidationError, ValueError) as first:
            problem = _describe(first)
    except LLMNoToolCall as error:
        records += error.records
        problem = f"you did not answer by calling the tool {tool['name']}"
    except LLMError as error:
        raise type(error)(str(error), records + error.records) from None

    repair = [
        *content,
        {
            "type": "text",
            "text": (
                f"Your previous answer could not be used: {problem}. "
                f"Answer again, correcting this, by calling the tool {tool['name']}."
            ),
        },
    ]
    try:
        result = client.call_tool(purpose=purpose, system=system, content=repair, tool=tool)
    except LLMNoToolCall as error:
        raise LLMBadOutput(
            "Claude did not give a structured answer.", records + error.records
        ) from None
    except LLMError as error:
        raise type(error)(str(error), records + error.records) from None
    records.append(result.record)
    try:
        return build(result.data), records
    except (ValidationError, ValueError):
        raise LLMBadOutput("Claude's answer was not in the required form.", records) from None
