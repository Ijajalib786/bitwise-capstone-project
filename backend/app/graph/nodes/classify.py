"""Decide the request type."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.graph.flags import compose_flags
from app.graph.parsed import parsed_of
from app.llm.classify import classify
from app.llm.images import load_model_images
from app.models.state import RequestState

NAME = "classify"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    blocks = load_model_images(deps.run_dir(state.run_id), state.images)
    classification, calls = classify(
        deps.client,
        parsed_of(state),
        blocks,
        deps.categories,
        override=state.category_override,
    )
    state.classification = classification
    state.reported_text = list(classification.ai_directed_text)
    state.llm_calls += calls
    state.flags = compose_flags(state, deps.threshold)
    emit(
        state,
        deps,
        NAME,
        f"Request type: {classification.category} (confidence {classification.confidence:.2f}).",
    )
    return state
