"""Events: every step is logged into the state, and passed on to a listener if one is set."""

from app.graph.deps import GraphDeps
from app.models.state import RequestState, RunEvent


def emit(
    state: RequestState, deps: GraphDeps, node: str, message: str, level: str = "info"
) -> None:
    """Messages are written by our code. They never contain email text or SQL."""
    event = RunEvent(node=node, message=message, level=level)
    state.events.append(event)
    if deps.listener is not None:
        try:
            deps.listener(state.run_id, event)
        except Exception:  # a broken listener must never stop a run
            pass
