"""The single place that puts the reviewer's flags together, in a fixed order."""

from app.categories.definition import UNKNOWN_CATEGORY
from app.llm.injection import injection_flags
from app.models.state import RequestState


def compose_flags(state: RequestState, threshold: float) -> list[str]:
    """Warnings about instructions aimed at an AI first, then an uncertain request type, then
    the checks on the values. The same order `run_ai_steps` uses."""
    text = f"{state.email.subject}\n{state.email.body_text}" if state.email else ""
    flags = injection_flags(text, state.reported_text)
    c = state.classification
    if c is not None and c.category != UNKNOWN_CATEGORY and c.confidence < threshold:
        flags.append(f"The request type is uncertain ({c.confidence:.2f}): {c.explanation}")
    return [*flags, *state.validation_flags]
