"""Check the values again. Runs after a reviewer's edit."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.graph.flags import compose_flags
from app.llm.validation import validate_extraction
from app.models.state import RequestState

NAME = "validate_fields"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    category = deps.categories[state.classification.category]
    data = state.extraction.model_copy(deep=True)
    # The reviewer is the source of an edited value. The checks only know "text" and images,
    # so they see it as text, and the real source is put back afterwards.
    for record, name in state.edited_fields:
        group = data.shared if record is None else data.records[record]
        if name in group:
            group[name] = group[name].model_copy(update={"source": "text"})
    checked, flags = validate_extraction(
        data,
        category,
        image_count=len(state.images),
        email_text=state.email.body_text,
        threshold=deps.threshold,
    )
    for record, name in state.edited_fields:
        group = checked.shared if record is None else checked.records[record]
        if name in group:
            group[name] = group[name].model_copy(update={"source": "reviewer"})
    state.extraction = checked
    state.validation_flags = flags
    state.flags = compose_flags(state, deps.threshold)
    emit(state, deps, NAME, f"Checked the values again; {len(flags)} flagged.")
    return state
