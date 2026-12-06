"""Write the package, but only for an approved script whose checks passed."""

import re

from app.audit.package import write_package
from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.reports import DecisionType, ExecutionReport
from app.models.state import RequestState, RunStatus

NAME = "finalize"


def _email_ref(state: RequestState) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]", "", state.source_name or "")[:100].strip()
    return name or f"{state.run_id} ({state.email.format if state.email else 'unknown'})"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    # The same rule as at the pause, repeated: this is the last gate before anything is released
    if state.review is None or state.review.decision is not DecisionType.APPROVE:
        raise ValueError("No approval.")
    if not state.can_approve or state.classification is None:
        raise ValueError("The checks have not passed for this script.")
    report = ExecutionReport(
        run_id=state.run_id,
        email_ref=_email_ref(state),
        classification=state.classification,
        extraction=state.extraction,
        sql=state.sql,
        static_report=state.static_report,
        sandbox_report=state.sandbox_report,
        review=state.review,
    )
    folder = write_package(deps.run_dir(state.run_id), report)
    state.package_path = folder.relative_to(deps.run_dir(state.run_id)).as_posix()
    state.status = RunStatus.APPROVED
    emit(state, deps, NAME, "Approved. The package was written.")
    return state
