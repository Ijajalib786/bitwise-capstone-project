"""The pause. Nothing is approved without a reviewer's decision, and a script that failed its
checks can never be approved."""

from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.graph.nodes.prepare_review import blocked_reason
from app.models.reports import DecisionType, ReviewDecision
from app.models.state import RequestState, RunStatus

NAME = "human_review"


def review_payload(state: RequestState) -> dict[str, Any]:
    """What the reviewer is shown at the pause."""
    return {
        "run_id": state.run_id,
        "category": state.classification.category if state.classification else None,
        "flags": state.flags,
        "extraction": state.extraction.model_dump(mode="json"),
        "sql": state.sql,
        "build_problems": state.build_problems,
        "static_report": state.static_report.model_dump(mode="json")
        if state.static_report
        else None,
        "sandbox_report": state.sandbox_report.model_dump(mode="json")
        if state.sandbox_report
        else None,
        "can_approve": state.can_approve,
        "blocked_reason": blocked_reason(state),
    }


def _refusal(state: RequestState, decision: ReviewDecision, deps: GraphDeps) -> str | None:
    if decision.decision is DecisionType.APPROVE and not state.can_approve:
        return (
            "Approval refused: the safety checks and the sandbox trial must pass for this script."
        )
    if decision.decision is DecisionType.EDIT:
        if state.edit_count >= deps.max_edits:
            return f"Edit refused: the limit of {deps.max_edits} edits was reached."
        category = deps.categories[state.classification.category]
        shared = {f.name for f in category.shared_fields}
        record = {f.name for f in category.record_fields}
        for edit in decision.edits:
            if edit.record is None:
                known = edit.field in shared
            else:
                known = edit.record < len(state.extraction.records) and edit.field in record
            if not known:
                return "Edit refused: it names a row or field that does not exist."
    return None


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    payload = review_payload(state) | {"edits_left": max(0, deps.max_edits - state.edit_count)}
    raw = interrupt(payload)  # the run stops here until a decision arrives
    state.review = None  # set only once the decision is accepted
    try:
        decision = raw if isinstance(raw, ReviewDecision) else ReviewDecision.model_validate(raw)
    except ValidationError:
        emit(state, deps, NAME, "The decision was not valid and was ignored.", "warning")
        return state
    problem = _refusal(state, decision, deps)
    if problem:
        emit(state, deps, NAME, problem, "warning")
        return state

    state.review = decision
    emit(state, deps, NAME, f"Reviewer decision: {decision.decision.value}.")
    if decision.decision is DecisionType.REJECT:
        state.status = RunStatus.REJECTED
    return state
