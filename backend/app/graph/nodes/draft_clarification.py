"""Draft a reply asking the sender for what is missing. It is only a draft: nothing is sent."""

from app.categories.definition import UNKNOWN_CATEGORY
from app.graph.deps import GraphDeps
from app.graph.events import emit
from app.graph.flags import compose_flags
from app.graph.parsed import parsed_of
from app.llm.clarify import draft_clarification
from app.models.reports import DecisionType
from app.models.state import RequestState, RunStatus

NAME = "draft_clarification"


def run(state: RequestState, deps: GraphDeps) -> RequestState:
    c = state.classification
    if state.review is not None and state.review.decision is DecisionType.CLARIFY:
        problems = [state.review.note]
    elif c is not None and c.category == UNKNOWN_CATEGORY:
        problems = ["The request does not match any supported correction type."]
        if c.explanation:
            problems.append(f"What we understood: {c.explanation}")
        state.validation_flags = problems
        state.flags = compose_flags(state, deps.threshold)
    else:
        problems = list(state.validation_flags)
    # Warnings about instructions aimed at an AI are for the reviewer: they are not in `problems`
    draft, calls = draft_clarification(deps.client, parsed_of(state), problems)
    state.clarification_draft = draft
    state.llm_calls += calls
    state.status = RunStatus.CLARIFICATION_SENT
    emit(state, deps, NAME, "Drafted a reply asking for the missing information.")
    return state
