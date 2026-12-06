"""The graph: email in, a pause for the reviewer, then the package, an edit loop, or an end."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph

from app.graph import routing
from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.graph.nodes import (
    apply_edits,
    build_sql,
    classify,
    draft_clarification,
    extract_fields,
    extract_images,
    finalize,
    human_review,
    parse_email,
    prepare_review,
    sandbox_test,
    static_checks,
    validate_fields,
)
from app.llm.errors import LLMError
from app.models.state import RequestState, RunStatus


class GraphState(TypedDict):
    # The whole run as plain JSON data, so what is saved never depends on our classes
    run: dict[str, Any]


NodeFn = Callable[[RequestState, GraphDeps], RequestState]


def _safe_error(node: str, error: Exception) -> str:
    # Messages from our own error types are written for users. Anything else could carry
    # paths, values or script text, so only its type is reported.
    from app.email_parser.errors import EmailParseError

    if isinstance(error, (LLMError, EmailParseError)):
        return f"{node} failed: {str(error)[:300]}"
    return f"{node} failed ({type(error).__name__})."


def _wrap(name: str, fn: NodeFn, deps: GraphDeps) -> Callable[[GraphState], GraphState]:
    def node(graph_state: GraphState) -> GraphState:
        state = RequestState.model_validate(graph_state["run"])
        with deps.tracer.node(state.run_id, name) as span:
            try:
                state = fn(state, deps)
            except GraphBubbleUp:
                raise  # the pause for review is not an error
            except Exception as error:
                state.status = RunStatus.FAILED
                state.error = _safe_error(name, error)
                emit(state, deps, name, state.error, "error")
                span.fail(state.error)
            span.finish(state)
        return {"run": state.model_dump(mode="json")}

    node.__name__ = name
    return node


def _route(function: Callable[[RequestState], str]) -> Callable[[GraphState], str]:
    return lambda graph_state: function(RequestState.model_validate(graph_state["run"]))


def open_checkpointer(path: Path) -> tuple[SqliteSaver, sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    return SqliteSaver(conn), conn


def build_graph(deps: GraphDeps, checkpointer: SqliteSaver):
    steps: dict[str, NodeFn] = {
        "parse_email": parse_email.run,
        "extract_images": extract_images.run,
        "classify": classify.run,
        "extract_fields": extract_fields.run,
        "validate_fields": validate_fields.run,
        "build_sql": build_sql.run,
        "static_checks": static_checks.run,
        "sandbox_test": sandbox_test.run,
        "prepare_review": prepare_review.run,
        "human_review": human_review.run,
        "apply_edits": apply_edits.run,
        "draft_clarification": draft_clarification.run,
        "finalize": finalize.run,
    }
    graph = StateGraph(GraphState)
    for name, fn in steps.items():
        graph.add_node(name, _wrap(name, fn, deps))

    def then(source: str, target: str) -> None:
        """A step that simply continues, unless the run has failed."""
        graph.add_conditional_edges(
            source,
            _route(routing.after_failure_check),
            {"continue": target, END: END},
        )

    graph.add_edge(START, "parse_email")
    then("parse_email", "extract_images")
    then("extract_images", "classify")
    graph.add_conditional_edges(
        "classify",
        _route(routing.after_classify),
        {
            "draft_clarification": "draft_clarification",
            "extract_fields": "extract_fields",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "extract_fields",
        _route(routing.after_extract),
        {"draft_clarification": "draft_clarification", "build_sql": "build_sql", END: END},
    )
    then("validate_fields", "build_sql")
    then("build_sql", "static_checks")
    then("static_checks", "sandbox_test")
    then("sandbox_test", "prepare_review")
    then("prepare_review", "human_review")
    graph.add_conditional_edges(
        "human_review",
        _route(routing.after_review),
        {
            "prepare_review": "prepare_review",
            "finalize": "finalize",
            "apply_edits": "apply_edits",
            "draft_clarification": "draft_clarification",
            END: END,
        },
    )
    then("apply_edits", "validate_fields")
    graph.add_edge("draft_clarification", END)
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)
