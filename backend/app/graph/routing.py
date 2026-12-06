"""Where the run goes next. A failed run always ends."""

from langgraph.graph import END

from app.categories.definition import UNKNOWN_CATEGORY
from app.models.reports import DecisionType
from app.models.state import RequestState, RunStatus


def after_classify(state: RequestState) -> str:
    if state.status is RunStatus.FAILED:
        return END
    if state.classification.category == UNKNOWN_CATEGORY:
        return "draft_clarification"
    return "extract_fields"


def after_extract(state: RequestState) -> str:
    if state.status is RunStatus.FAILED:
        return END
    return "build_sql" if state.extraction.records else "draft_clarification"


def after_failure_check(state: RequestState) -> str:
    """For steps that simply continue, unless the run has failed."""
    return END if state.status is RunStatus.FAILED else "continue"


def after_review(state: RequestState) -> str:
    if state.status is RunStatus.FAILED:
        return END
    decision = state.review.decision if state.review else None
    if decision is None:
        return "prepare_review"  # the decision was refused or invalid: ask again
    if decision is DecisionType.APPROVE:
        return "finalize"
    if decision is DecisionType.EDIT:
        return "apply_edits"
    if decision is DecisionType.CLARIFY:
        return "draft_clarification"
    return END  # rejected
