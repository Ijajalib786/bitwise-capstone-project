"""Check that every verified image can be prepared for Claude."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.llm.images import load_model_images
from app.models.state import RequestState

NAME = "extract_images"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    # The prepared images are not kept: they are large, and the state must stay small
    blocks = load_model_images(deps.run_dir(state.run_id), state.images)
    emit(state, deps, NAME, f"{len(blocks)} image(s) ready for the model.")
    return state
