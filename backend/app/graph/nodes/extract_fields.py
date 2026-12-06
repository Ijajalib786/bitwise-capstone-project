"""Ask Claude for the values to change. The checks on them run inside `extract`."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.graph.flags import compose_flags
from app.graph.parsed import parsed_of
from app.llm.extract import extract
from app.llm.images import load_model_images
from app.models.state import RequestState

NAME = "extract_fields"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    category = deps.categories[state.classification.category]
    blocks = load_model_images(deps.run_dir(state.run_id), state.images)
    result = extract(deps.client, parsed_of(state), blocks, category, threshold=deps.threshold)
    state.extraction = result.extracted
    state.validation_flags = list(result.flags)
    state.reported_text += result.ai_directed_text
    state.llm_calls += result.calls
    state.flags = compose_flags(state, deps.threshold)
    emit(
        state,
        deps,
        NAME,
        f"Found {len(result.extracted.records)} row(s); {len(result.flags)} check(s) flagged.",
    )
    return state
