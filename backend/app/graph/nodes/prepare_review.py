"""Mark the run as waiting for a reviewer. A separate step so the status is saved before the
pause."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.state import RequestState, RunStatus

NAME = "prepare_review"


def blocked_reason(state: RequestState) -> str | None:
    if state.can_approve:
        return None
    if state.sql is None:
        return "No script could be built from these values."
    if state.static_report is None or not state.static_report.passed:
        return "The safety checks did not pass."
    return "The sandbox trial did not pass."


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    state.status = RunStatus.AWAITING_REVIEW
    reason = blocked_reason(state)
    if reason:
        emit(state, deps, NAME, f"Waiting for review. Approval is blocked: {reason}", "warning")
    else:
        emit(state, deps, NAME, "Waiting for review.")
    return state
