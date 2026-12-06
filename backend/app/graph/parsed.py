"""Rebuild the parser's result from the saved state."""

from app.models.state import ParsedEmail, RequestState


def parsed_of(state: RequestState) -> ParsedEmail:
    if state.email is None:
        raise ValueError("The email has not been read yet.")
    return ParsedEmail(
        email=state.email,
        images=state.images,
        skipped=state.skipped,
        warnings=state.parse_warnings,
    )
