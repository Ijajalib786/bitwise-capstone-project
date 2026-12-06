"""Report the sandbox trial (it ran inside `build_sql`, and was rolled back)."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.state import RequestState

NAME = "sandbox_test"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    report = state.sandbox_report
    if report is None:
        emit(state, deps, NAME, "The sandbox trial was not run.", "warning")
    elif report.passed:
        emit(state, deps, NAME, f"Sandbox trial passed: {report.actual_rows} row(s), rolled back.")
    else:
        emit(state, deps, NAME, "The sandbox trial failed.", "warning")
    return state
