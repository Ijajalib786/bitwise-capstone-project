"""The connection to Claude.

One call = a system prompt, one user message, and ONE tool for Claude to answer through, so
the answer arrives as structured data rather than free text. Rate limits, overload and server
errors are retried by the SDK with exponential backoff.

Two things differ between models, so the client adapts instead of assuming:
- Newer models refuse a *forced* tool choice. The default is therefore "auto": the prompt says
  to call the tool, and a reply without a tool call is repaired once (see structured.py).
  `force_tool=True` is available for models that accept it.
- Thinking is switched off, because these calls are simple and thinking tokens count against
  the output limit. If a model rejects that setting, the client drops it and remembers.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
import httpx2  # the Anthropic SDK's HTTP library (not the same package as httpx)

from app.config import Settings
from app.llm.errors import LLMBadOutput, LLMNoToolCall, LLMRequestRejected, LLMUnavailable
from app.models.llm import CallPurpose, CallRecord

log = logging.getLogger(__name__)


@dataclass
class ToolResult:
    data: dict[str, Any]  # the tool's input, exactly as Claude produced it: still untrusted
    record: CallRecord


class LLMClient(Protocol):
    model: str

    def call_tool(
        self,
        *,
        purpose: CallPurpose,
        system: str,
        content: list[dict[str, Any]],
        tool: dict[str, Any],
    ) -> ToolResult: ...


def _api_message(error: anthropic.APIStatusError) -> str:
    """The API's own explanation, without the surrounding JSON, plus the request ID for support."""
    body = error.body if isinstance(error.body, dict) else {}
    inner = body.get("error")
    text = inner.get("message") if isinstance(inner, dict) else None
    text = " ".join(str(text or error.message).split())[:300]
    request_id = getattr(error, "request_id", None)
    return f"{text} (request {request_id})" if request_id else text


class AnthropicClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        timeout: float = 60.0,
        max_retries: int = 4,
        max_output_tokens: int = 4096,
        force_tool: bool = False,
        http_client: httpx2.Client | None = None,
    ):
        if not api_key.strip():
            raise LLMRequestRejected(
                "No Anthropic API key is set. Add ANTHROPIC_API_KEY to config/.env."
            )
        self.model = model
        self._max_output_tokens = max_output_tokens
        self._force_tool = force_tool
        self._thinking_off = True  # dropped for good if the model rejects it
        self._requests = 0

        # Count HTTP requests, so a call that needed retries shows it in its record
        http_client = http_client or anthropic.DefaultHttpxClient()
        hooks = http_client.event_hooks
        http_client.event_hooks = {**hooks, "request": [*hooks["request"], self._count_request]}
        self._client = anthropic.Anthropic(
            api_key=api_key, timeout=timeout, max_retries=max_retries, http_client=http_client
        )

    @classmethod
    def from_settings(cls, settings: Settings, model: str | None = None) -> "AnthropicClient":
        return cls(
            settings.anthropic_api_key.get_secret_value(),
            model or settings.anthropic_model,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            max_output_tokens=settings.llm_max_output_tokens,
        )

    def _count_request(self, _request: httpx2.Request) -> None:
        self._requests += 1

    def _create(self, kwargs: dict[str, Any]):
        """One request, with failures turned into our own error types."""
        try:
            return self._client.messages.create(**kwargs)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise LLMRequestRejected(
                "Anthropic did not accept the API key, or it lacks permission for this model."
            ) from None
        except anthropic.NotFoundError:
            raise LLMRequestRejected(f"The model '{self.model}' was not found.") from None
        except (anthropic.APITimeoutError, anthropic.APIConnectionError):
            raise LLMUnavailable("Could not reach Anthropic. Try again shortly.") from None
        except anthropic.BadRequestError:
            raise  # the caller decides whether a setting can be dropped
        except anthropic.APIStatusError as error:
            if error.status_code in (408, 409, 429) or error.status_code >= 500:
                raise LLMUnavailable(
                    f"Anthropic is busy or unavailable (HTTP {error.status_code}). "
                    "Try again shortly."
                ) from None
            raise LLMRequestRejected(
                f"Anthropic returned an error (HTTP {error.status_code}): {_api_message(error)}"
            ) from None

    def call_tool(
        self,
        *,
        purpose: CallPurpose,
        system: str,
        content: list[dict[str, Any]],
        tool: dict[str, Any],
    ) -> ToolResult:
        self._requests = 0
        started = time.perf_counter()
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self._max_output_tokens,
            "system": system,
            "messages": [{"role": "user", "content": content}],
            "tools": [tool],
            "tool_choice": (
                {"type": "tool", "name": tool["name"]} if self._force_tool else {"type": "auto"}
            ),
        }
        if self._thinking_off:
            kwargs["thinking"] = {"type": "disabled"}

        response = None
        for _ in range(3):  # the first try, and up to two settings dropped after a rejection
            try:
                response = self._create(kwargs)
                break
            except anthropic.BadRequestError as error:
                problem = _api_message(error)
                if "thinking" in problem.lower() and "thinking" in kwargs:
                    del kwargs["thinking"]
                    self._thinking_off = False
                elif "tool_choice" in problem.lower() and kwargs["tool_choice"]["type"] != "auto":
                    kwargs["tool_choice"] = {"type": "auto"}
                    self._force_tool = False
                else:
                    raise LLMRequestRejected(f"Anthropic rejected the request: {problem}") from None
        if response is None:
            raise LLMRequestRejected("Anthropic rejected the request settings.")
        latency_ms = round((time.perf_counter() - started) * 1000)

        usage = response.usage
        record = CallRecord(
            purpose=purpose,
            model=self.model,
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            latency_ms=latency_ms,
            request_id=getattr(response, "_request_id", None),
            attempts=max(self._requests, 1),
        )
        log.debug(
            "llm call %s model=%s tokens=%s/%s",
            purpose,
            self.model,
            record.input_tokens,
            record.output_tokens,
        )

        if response.stop_reason == "max_tokens":
            raise LLMBadOutput("Claude's answer was cut off because it was too long.", [record])
        block = next(
            (b for b in response.content if b.type == "tool_use" and b.name == tool["name"]), None
        )
        if block is None or not isinstance(block.input, dict):
            raise LLMNoToolCall("Claude did not return the requested structured answer.", [record])
        return ToolResult(data=dict(block.input), record=record)
