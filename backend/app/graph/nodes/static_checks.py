"""Report the result of the safety checks (they ran inside `build_sql`)."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.state import RequestState

NAME = "static_checks"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    report = state.static_report
    if report is None:
        emit(state, deps, NAME, "No script, so nothing was checked.", "warning")
    elif report.passed:
        emit(state, deps, NAME, f"All {len(report.checks)} safety checks passed.")
    else:
        failed = [c.rule for c in report.checks if not c.passed]
        emit(state, deps, NAME, f"Safety checks failed: {', '.join(failed)}.", "warning")
    return state
