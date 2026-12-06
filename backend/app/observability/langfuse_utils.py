"""Traces in Langfuse: one trace per run, a span per graph step, a generation per Claude call.

Everything here is best effort. A problem with Langfuse is logged and ignored: it can never
stop or fail a run. With no keys the `Tracer` does nothing. Images and SQL are never sent. The
email text, extracted values and Claude's answers are sent only when `capture_content` is on.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from app.config import Settings
from app.llm.client import LLMClient, ToolResult
from app.models.llm import CallPurpose
from app.models.reports import ReviewDecision
from app.models.state import RequestState

log = logging.getLogger("scriptsmith.langfuse")


class NodeSpan:
    """Handle for the span of one graph step. Does nothing here; Langfuse's version records."""

    def finish(self, state: RequestState) -> None: ...

    def fail(self, message: str) -> None: ...


class Tracer:
    """The do-nothing tracer, used when Langfuse is not configured."""

    enabled = False

    @contextmanager
    def node(self, run_id: str, name: str) -> Iterator[NodeSpan]:
        yield NodeSpan()

    def wrap_client(self, client: LLMClient) -> LLMClient:
        return client

    def scores(self, state: RequestState) -> None: ...

    def decision(self, run_id: str, decision: ReviewDecision, outcome: str) -> None: ...

    def shutdown(self) -> None: ...


def _safe(function):
    """Run a tracing call; log and swallow any failure."""

    def wrapper(*args: Any, **kwargs: Any):
        try:
            return function(*args, **kwargs)
        except Exception as error:
            log.warning("Langfuse call failed: %s", type(error).__name__)
            return None

    return wrapper


def trace_id_for(run_id: str) -> str:
    from langfuse import Langfuse

    return Langfuse.create_trace_id(seed=run_id)


def readable_input(content: list[dict[str, Any]]) -> str:
    """The text of a request to Claude. Images are never included, only a placeholder."""
    parts, images = [], 0
    for block in content:
        if block.get("type") == "text":
            parts.append(str(block.get("text", "")))
        elif block.get("type") == "image":
            images += 1
            parts.append(f"[image {images}]")
    return "\n".join(parts)


class _LangfuseNodeSpan(NodeSpan):
    def __init__(self, observation: Any):
        self._observation = observation

    @_safe
    def finish(self, state: RequestState) -> None:
        self._observation.update(
            output={
                "status": state.status.value,
                "flags": len(state.flags),
                "rows": len(state.extraction.records),
            }
        )

    @_safe
    def fail(self, message: str) -> None:
        self._observation.update(level="ERROR", status_message=message)


class TracingClient:
    """Wraps the Claude client and records every call as a generation."""

    def __init__(self, inner: LLMClient, langfuse: Any, capture_content: bool):
        self._inner = inner
        self._lf = langfuse
        self._capture = capture_content
        self.model = inner.model

    def call_tool(
        self,
        *,
        purpose: CallPurpose,
        system: str,
        content: list[dict[str, Any]],
        tool: dict[str, Any],
    ) -> ToolResult:
        try:
            manager = self._lf.start_as_current_observation(
                name=purpose,
                as_type="generation",
                model=self._inner.model,
                input=readable_input(content) if self._capture else None,
                metadata={"tool": tool.get("name")},
            )
            generation = manager.__enter__()
        except Exception as error:
            log.warning("Langfuse call failed: %s", type(error).__name__)
            return self._inner.call_tool(purpose=purpose, system=system, content=content, tool=tool)
        try:
            result = self._inner.call_tool(
                purpose=purpose, system=system, content=content, tool=tool
            )
        except Exception as error:
            self._update(
                generation, level="ERROR", status_message=f"{type(error).__name__}: {error}"[:300]
            )
            self._leave(manager)
            raise
        record = result.record
        self._update(
            generation,
            output=result.data if self._capture else None,
            usage_details={
                "input": record.input_tokens,
                "output": record.output_tokens,
                "cache_read_input_tokens": record.cache_read_tokens,
                "cache_creation_input_tokens": record.cache_write_tokens,
            },
            metadata={
                "tool": tool.get("name"),
                "latency_ms": record.latency_ms,
                "attempts": record.attempts,
                "request_id": record.request_id,
            },
        )
        self._leave(manager)
        return result

    @staticmethod
    @_safe
    def _update(generation: Any, **fields: Any) -> None:
        generation.update(**fields)

    @staticmethod
    @_safe
    def _leave(manager: Any) -> None:
        manager.__exit__(None, None, None)


class LangfuseTracer(Tracer):
    enabled = True

    def __init__(self, langfuse: Any, capture_content: bool = True):
        self._lf = langfuse
        self._capture = capture_content

    @contextmanager
    def node(self, run_id: str, name: str) -> Iterator[NodeSpan]:
        manager = None
        try:
            manager = self._lf.start_as_current_observation(
                trace_context={"trace_id": trace_id_for(run_id)},
                name=name,
                as_type="span",
                metadata={"run_id": run_id},
            )
            observation = manager.__enter__()
        except Exception as error:
            log.warning("Langfuse call failed: %s", type(error).__name__)
            manager = None
            observation = None
        try:
            yield _LangfuseNodeSpan(observation) if observation is not None else NodeSpan()
        finally:
            if manager is not None:
                _safe(manager.__exit__)(None, None, None)

    def wrap_client(self, client: LLMClient) -> LLMClient:
        return TracingClient(client, self._lf, self._capture)  # type: ignore[return-value]

    @_safe
    def scores(self, state: RequestState) -> None:
        trace_id = trace_id_for(state.run_id)
        confidences = [
            f.confidence
            for group in [state.extraction.shared, *state.extraction.records]
            for f in group.values()
            if f.value is not None
        ]
        numbers: dict[str, float] = {"flag_count": float(len(state.flags))}
        if confidences:
            numbers["min_confidence"] = min(confidences)
        for name, value in numbers.items():
            self._lf.create_score(name=name, value=value, trace_id=trace_id, data_type="NUMERIC")
        for name, report in (
            ("static_checks_passed", state.static_report),
            ("sandbox_passed", state.sandbox_report),
        ):
            if report is not None:
                self._lf.create_score(
                    name=name, value=float(report.passed), trace_id=trace_id, data_type="BOOLEAN"
                )

    @_safe
    def decision(self, run_id: str, decision: ReviewDecision, outcome: str) -> None:
        comment = decision.reason or decision.note
        self._lf.create_score(
            name="reviewer_decision",
            value=decision.decision.value,
            trace_id=trace_id_for(run_id),
            data_type="CATEGORICAL",
            comment=(f"{outcome}: {comment}" if comment else outcome)[:500],
        )
        if decision.edits:
            self._lf.create_score(
                name="reviewer_edits",
                value=float(len(decision.edits)),
                trace_id=trace_id_for(run_id),
                data_type="NUMERIC",
            )

    @_safe
    def shutdown(self) -> None:
        self._lf.flush()
        self._lf.shutdown()


def make_tracer(settings: Settings) -> Tracer:
    """A Langfuse tracer if both keys are set, otherwise the do-nothing one."""
    public = settings.langfuse_public_key.get_secret_value()
    secret = settings.langfuse_secret_key.get_secret_value()
    if not (public and secret):
        return Tracer()
    try:
        from langfuse import Langfuse

        client = Langfuse(public_key=public, secret_key=secret, base_url=settings.langfuse_base_url)
    except Exception as error:
        log.warning("Langfuse could not start: %s", type(error).__name__)
        return Tracer()
    return LangfuseTracer(client, settings.langfuse_capture_content)


__all__ = ["LangfuseTracer", "NodeSpan", "Tracer", "TracingClient", "make_tracer"]
