"""Build the script, check it and try it on the sandbox, through `prepare_script`."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.state import RequestState

NAME = "build_sql"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    category = deps.categories[state.classification.category]
    result = deps.build_script(category, state.extraction, state.run_id)
    # Anything from an earlier script is dropped, so old reports can never vouch for new SQL
    state.sql = result.sql
    state.build_problems = result.build_problems
    state.static_report = result.static_report
    state.sandbox_report = result.sandbox_report
    if result.sql is None:
        emit(state, deps, NAME, "The script could not be built.", "warning")
    else:
        emit(state, deps, NAME, "Built the script.")
    return state
