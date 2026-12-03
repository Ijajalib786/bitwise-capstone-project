"""Errors from the language-model layer. Messages are safe to show: they never contain the API
key, and never quote the email."""

from app.models.llm import CallRecord


class LLMError(Exception):
    def __init__(self, message: str, records: list[CallRecord] | None = None):
        super().__init__(message)
        # Calls already made before the failure, so their cost is still counted
        self.records = records or []


class LLMUnavailable(LLMError):
    """Claude could not be reached, or stayed overloaded after the automatic retries."""


class LLMRequestRejected(LLMError):
    """The request will never work as sent: no or wrong API key, unknown model, bad request."""


class LLMBadOutput(LLMError):
    """Claude answered, but not in the required form, even after one repair attempt."""


class LLMNoToolCall(LLMBadOutput):
    """Claude replied in plain text instead of calling the tool. Worth one repair attempt."""
