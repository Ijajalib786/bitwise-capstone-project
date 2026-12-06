"""Apply a reviewer's edits to the values. They are checked and the script rebuilt afterwards."""

from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.models.fields import FieldValue
from app.models.state import RequestState, RunStatus

NAME = "apply_edits"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    decision = state.review
    for edit in decision.edits:
        group = (
            state.extraction.shared
            if edit.record is None
            else state.extraction.records[edit.record]
        )
        group[edit.field] = FieldValue(
            value=edit.value, confidence=1.0, source="reviewer", note="Edited by the reviewer."
        )
        if (edit.record, edit.field) not in state.edited_fields:
            state.edited_fields.append((edit.record, edit.field))
    state.edit_count += 1
    state.review = None
    state.status = RunStatus.PROCESSING
    emit(state, deps, NAME, f"Applied {len(decision.edits)} edit(s).")
    return state
